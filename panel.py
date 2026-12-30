#!/usr/bin/env python3
"""Cherry Server Panel - a self-hosted Minecraft server panel.
Python 3.9+. No third-party packages required (psutil is optional, for CPU/RAM stats)."""
import os, sys, re, json, time, shutil, secrets, hashlib, hmac, threading, subprocess, zipfile, logging
import logging.handlers
import tempfile, collections, datetime, socket, signal, base64, ctypes, ssl, copy, struct
import glob
import functools
import urllib.request, urllib.parse, urllib.error, uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

try:
    import psutil
except Exception:
    psutil = None

import update

VERSION = "2.2"
BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE, "panel_config.json")
REG_PATH = os.path.join(BASE, "panel_installed.json")
LEGACY_REG_PATH = REG_PATH
STATIC = os.path.join(BASE, "static")
BACKUP_DIR = os.path.join(BASE, "backups")
LEGACY_BACKUP_DIR = BACKUP_DIR
SERVER_PROFILES_PATH = os.path.join(BASE, "panel_servers.json")
PANEL_JOBS_PATH = os.path.join(BASE, "panel_jobs.json")
PANEL_LOG_PATH = os.path.join(BASE, "panel.log")
LEGACY_TASKS_PATH = os.path.join(BASE, "panel_tasks.json")
UA = "cherry-server-panel/2.0 (self-hosted)"
MR = "https://api.modrinth.com/v2"

PERMISSIONS = (
    "overview", "console_read", "console_command", "server_power", "players", "files",
    "plugins", "backups", "settings", "tasks", "users", "discord", "customization", "audit",
)
API_TOKEN_PERMISSIONS = tuple(permission for permission in PERMISSIONS if permission != "users")
SERVER_PROFILE_KEYS = (
    "server_dir", "jar", "java_path", "xms", "xmx", "jvm_args", "server_args",
    "auto_start", "restart_on_crash", "stop_timeout", "restart_times", "restart_warn",
    "maintenance_mode", "maintenance_message", "startup_profiles", "backup_enabled",
    "backup_time", "backup_keep", "backup_before_restart", "backup_type",
    "backup_compression", "backup_compression_level", "queue_mode", "plugin_auto_check",
    "plugin_update_interval", "plugin_auto_queue", "plugin_update_loader",
    "plugin_update_exclusions", "plugin_update_last_check", "plugin_update_available",
    "plugin_update_error", "plugin_backup_before_update",
)
DEFAULT_ROLES = {
    "viewer": {"permissions": ["overview"]},
    "moderator": {"permissions": ["overview", "console_read", "server_power", "players"]},
}
DEFAULTS = dict(
    host="0.0.0.0", port=8080,
    active_server_profile="default",
    server_dir="server", jar="server.jar",
    java_path="java", xms="2G", xmx="4G", jvm_args="", server_args="nogui",
    auto_start=False, restart_on_crash=True, stop_timeout=600,
    restart_times=["05:00"], restart_warn=True,
    maintenance_mode=False, maintenance_message="Server maintenance in progress. Please try again later.",
    startup_profiles=[],
    backup_enabled=False, backup_time="04:30", backup_keep=7, backup_before_restart=False,
    backup_type="full", backup_compression=True, backup_compression_level=1,
    queue_mode=False, users={},
    roles=DEFAULT_ROLES, session_timeout_minutes=120,
    https_enabled=False, https_certfile="", https_keyfile="",
    dashboard_thresholds={"cpu": 90, "tps": 18.0, "mspt": 50.0, "ram": 90, "disk": 10},
    date_time_format="locale", owner_dashboard={},
    public_status_enabled=False, public_status_title="Minecraft Server Status",
    api_tokens=[],
    plugin_auto_check=True, plugin_update_interval=60, plugin_auto_queue=False, plugin_update_loader="paper",
    plugin_update_exclusions=[], plugin_update_last_check=0,
    plugin_update_available=0, plugin_update_error="",
    plugin_backup_before_update=True,
    discord_webhook="", discord_token="", discord_channel="", discord_changelog_webhook="", discord_changelog_channel="",
    discord_plugin_install_template="Installed {plugin} {new_version} at {timestamp}",
    discord_plugin_update_template="Updated {plugin} from {old_version} to {new_version} at {timestamp}",
    discord_events=["start", "stop", "restart", "crash", "backup", "backup_failure", "backup_progress",
                    "plugin_install", "plugin_update", "plugin_remove", "task_failure",
                    "performance_warning"], discord_events_version=4,
    discord_event_channels={}, discord_embed_enabled=False, discord_embed_title="Cherry Server Panel",
    discord_embed_footer="Server notifications", discord_embed_color="#eb87aa",
    discord_performance_tps_threshold=18.0, discord_performance_mspt_threshold=50.0,
    discord_performance_cooldown=900,
    pw_salt="", pw_hash="",
)


class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def normalize_roles(roles):
    clean = copy.deepcopy(DEFAULT_ROLES)
    if not isinstance(roles, dict):
        return clean
    for name, value in roles.items():
        if (not isinstance(name, str) or name == "owner" or
                not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", name) or not isinstance(value, dict)):
            continue
        permissions = value.get("permissions")
        if isinstance(permissions, list):
            clean[name] = {"permissions": list(dict.fromkeys(
                permission for permission in permissions if permission in PERMISSIONS))}
    return clean


def _dpapi(data, protect):
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    input_buffer = ctypes.create_string_buffer(data, len(data))
    input_blob = DataBlob(len(data), ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output_blob = DataBlob()
    flags = 1
    if protect:
        function = crypt32.CryptProtectData
        function.argtypes = [ctypes.POINTER(DataBlob), wintypes.LPCWSTR, ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)]
        function.restype = wintypes.BOOL
        ok = function(ctypes.byref(input_blob), "Cherry Server Panel", None, None, None,
                      flags, ctypes.byref(output_blob))
    else:
        function = crypt32.CryptUnprotectData
        function.argtypes = [ctypes.POINTER(DataBlob), ctypes.POINTER(wintypes.LPWSTR),
                             ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                             wintypes.DWORD, ctypes.POINTER(DataBlob)]
        function.restype = wintypes.BOOL
        ok = function(ctypes.byref(input_blob), None, None, None, None,
                      flags, ctypes.byref(output_blob))
    if not ok:
        raise OSError(ctypes.get_last_error(), "Windows credential protection failed")
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree(output_blob.pbData)


def protect_secret(value):
    if not isinstance(value, str) or not value or value.startswith("dpapi:") or os.name != "nt":
        return value
    encrypted = _dpapi(value.encode("utf-8"), True)
    return "dpapi:" + base64.b64encode(encrypted).decode("ascii")


def unprotect_secret(value):
    if not isinstance(value, str) or not value.startswith("dpapi:"):
        return value
    if os.name != "nt":
        raise ApiError("A saved credential is protected by Windows DPAPI and must be opened under the same Windows account.", 500)
    try:
        encrypted = base64.b64decode(value[6:], validate=True)
        return _dpapi(encrypted, False).decode("utf-8")
    except (ValueError, UnicodeDecodeError, OSError) as e:
        raise ApiError(f"Could not decrypt a saved credential with this Windows account: {e}", 500)


def protect_cfg(config):
    saved = copy.deepcopy(config)
    for key in ("discord_webhook", "discord_token", "discord_changelog_webhook"):
        saved[key] = protect_secret(saved.get(key, ""))
    users = saved.get("users", {})
    if isinstance(users, dict):
        for user in users.values():
            if isinstance(user, dict):
                for key in ("totp_secret", "totp_pending_secret"):
                    user[key] = protect_secret(user.get(key, ""))
    return saved


# ---------------------------------------------------------------- config
_cfg_lock = threading.RLock()
_audit_lock = threading.RLock()
AUDIT_PATH = os.path.join(BASE, "panel_audit.json")
_state_file_lock = threading.RLock()
_profile_lock = threading.RLock()
_logger = logging.getLogger("cherry_server_panel")
_logger.propagate = False
_logger.addHandler(logging.NullHandler())


def atomic_write_json(path, data, indent=2):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".cherry-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, indent=indent)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.remove(temporary)
        except FileNotFoundError:
            pass
        raise


class JsonLogFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "time": datetime.datetime.fromtimestamp(record.created).astimezone().isoformat(),
            "level": record.levelname, "event": getattr(record, "event_name", record.getMessage()),
            "logger": record.name,
        }
        fields = getattr(record, "event_fields", {})
        if fields:
            entry["fields"] = fields
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging():
    if any(isinstance(handler, logging.handlers.RotatingFileHandler) for handler in _logger.handlers):
        return
    handler = logging.handlers.RotatingFileHandler(
        PANEL_LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=4, encoding="utf-8",
    )
    handler.setFormatter(JsonLogFormatter())
    _logger.addHandler(handler)
    _logger.setLevel(logging.INFO)
    _logger.propagate = False


def log_event(level, event, **fields):
    _logger.log(level, event, extra={"event_name": event, "event_fields": fields})


def record_audit(event, message, actor="", ip="", details=""):
    entry = {
        "id": uuid.uuid4().hex[:12], "time": int(time.time()), "event": str(event)[:60],
        "message": str(message)[:240], "actor": str(actor)[:64], "ip": str(ip)[:64],
        "details": str(details)[:500],
    }
    try:
        with _audit_lock:
            try:
                with open(AUDIT_PATH, encoding="utf-8") as f:
                    items = json.load(f)
                if not isinstance(items, list):
                    raise ValueError("Audit log has an invalid format")
            except FileNotFoundError:
                items = []
            items.insert(0, entry)
            items = items[:2000]
            atomic_write_json(AUDIT_PATH, items)
    except (OSError, ValueError) as e:
        SERVER.add(f"[panel] Could not write audit log: {e}")


def audit_entries(limit=100):
    with _audit_lock:
        try:
            with open(AUDIT_PATH, encoding="utf-8") as f:
                entries = json.load(f)
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            raise ApiError(f"Could not read audit log: {e}", 500)
    if not isinstance(entries, list):
        raise ApiError("Audit log has an invalid format", 500)
    return entries[:max(1, min(int(limit), 500))]


def load_cfg():
    with _cfg_lock:
        c = copy.deepcopy(DEFAULTS)
        try:
            with open(CFG_PATH, encoding="utf-8") as f:
                saved = json.load(f)
                if not isinstance(saved, dict):
                    raise ApiError("panel_config.json must contain a JSON object", 500)
                c.update(saved)
                if saved.get("discord_events_version") != 3:
                    events = c.get("discord_events")
                    events = events if isinstance(events, list) else []
                    c["discord_events"] = list(dict.fromkeys(events + [
                        "restart", "backup_failure", "plugin_install", "plugin_update",
                        "plugin_remove", "task_failure", "performance_warning"]))
                    c["discord_events_version"] = 3
                if saved.get("discord_events_version", 0) < 4:  # the live backup tracker is new
                    c["discord_events"] = list(dict.fromkeys(c["discord_events"] + ["backup_progress"]))
                    c["discord_events_version"] = 4
                if not isinstance(c.get("discord_event_channels"), dict):
                    c["discord_event_channels"] = {}
        except FileNotFoundError:
            pass
        except ApiError:
            raise
        except (OSError, ValueError, TypeError):
            _logger.exception("configuration_load_failed")
            raise ApiError("Could not read panel_config.json. Check the panel log for details.", 500)
        c["roles"] = normalize_roles(c.get("roles"))
        raw_users = c.get("users")
        users = {}
        if isinstance(raw_users, dict):
            for name, user in raw_users.items():
                if (not isinstance(name, str) or name == "owner" or
                        not re.fullmatch(r"[a-z0-9_-]{2,24}", name) or not isinstance(user, dict)):
                    continue
                role = user.get("role")
                users[name] = {**user, "role": role if isinstance(role, str) and role in c["roles"] else "viewer",
                               "disabled": bool(user.get("disabled", False))}
        c["users"] = users
        if not isinstance(c.get("active_server_profile"), str) or not re.fullmatch(
                r"[a-f0-9]{12}|default", c["active_server_profile"]):
            c["active_server_profile"] = "default"
        if not isinstance(c.get("public_status_enabled"), bool):
            raise ApiError("public_status_enabled in panel_config.json must be true or false", 500)
        title = c.get("public_status_title", DEFAULTS["public_status_title"])
        if not isinstance(title, str) or not title.strip() or len(title) > 80:
            raise ApiError("public_status_title in panel_config.json must be 1-80 characters", 500)
        c["public_status_title"] = title.strip()
        tokens = c.get("api_tokens")
        if not isinstance(tokens, list):
            raise ApiError("api_tokens in panel_config.json must be a list", 500)
        clean_tokens = []
        for item in tokens:
            if (not isinstance(item, dict) or
                    not re.fullmatch(r"[a-f0-9]{12}", str(item.get("id", ""))) or
                    not isinstance(item.get("name"), str) or not item["name"].strip() or
                    len(item["name"]) > 48 or not isinstance(item.get("hash"), str) or
                    not re.fullmatch(r"[a-f0-9]{64}", item["hash"]) or
                    not isinstance(item.get("permissions"), list) or
                    any(not isinstance(permission, str) for permission in item["permissions"])):
                raise ApiError("An API token entry in panel_config.json is invalid", 500)
            try:
                created = int(item.get("created", 0))
            except (TypeError, ValueError, OverflowError):
                raise ApiError("An API token timestamp in panel_config.json is invalid", 500)
            clean_tokens.append({
                "id": item["id"], "name": item["name"].strip(), "hash": item["hash"],
                "permissions": [permission for permission in item["permissions"]
                                if permission in API_TOKEN_PERMISSIONS],
                "created": max(0, created),
            })
        c["api_tokens"] = clean_tokens
        try:
            c["session_timeout_minutes"] = max(5, min(1440, int(c.get("session_timeout_minutes", 120))))
        except (TypeError, ValueError, OverflowError):
            c["session_timeout_minutes"] = DEFAULTS["session_timeout_minutes"]
        thresholds = c.get("dashboard_thresholds")
        c["dashboard_thresholds"] = {
            **DEFAULTS["dashboard_thresholds"],
            **(thresholds if isinstance(thresholds, dict) else {}),
        }
        if not isinstance(c.get("owner_dashboard"), dict):
            c["owner_dashboard"] = {}
        if c.get("date_time_format") not in ("locale", "iso", "us", "eu"):
            c["date_time_format"] = "locale"
        for key in ("discord_webhook", "discord_token", "discord_changelog_webhook"):
            c[key] = unprotect_secret(c.get(key, ""))
        for user in c["users"].values():
            for key in ("totp_secret", "totp_pending_secret"):
                user[key] = unprotect_secret(user.get(key, ""))
        return c


def save_cfg(c):
    with _cfg_lock:
        atomic_write_json(CFG_PATH, protect_cfg(c))


def server_profile_config(config):
    return {key: copy.deepcopy(config.get(key, DEFAULTS[key])) for key in SERVER_PROFILE_KEYS}


def validate_server_profile_config(config):
    if not isinstance(config, dict):
        raise ApiError("Server profile configuration must be an object")
    unknown = set(config) - set(SERVER_PROFILE_KEYS)
    if unknown:
        raise ApiError("Server profile contains unsupported settings")
    result = copy.deepcopy(DEFAULTS)
    result.update(config)
    if not isinstance(result["server_dir"], str) or not result["server_dir"].strip() or "\x00" in result["server_dir"]:
        raise ApiError("Server profile folder is invalid")
    if (not isinstance(result["jar"], str) or not result["jar"] or
            os.path.isabs(result["jar"]) or ".." in result["jar"] or "\x00" in result["jar"]):
        raise ApiError("Server profile jar must be a relative path inside its server folder")
    if not re.fullmatch(r"\d+[MmGg]", str(result["xms"])) or not re.fullmatch(r"\d+[MmGg]", str(result["xmx"])):
        raise ApiError("Server profile memory values must look like 2G or 2048M")
    for key in ("java_path", "jvm_args", "server_args"):
        if not isinstance(result[key], str) or len(result[key]) > 2000 or "\x00" in result[key]:
            raise ApiError(f"Server profile {key} is invalid")
    try:
        result["stop_timeout"] = int(result["stop_timeout"])
        result["backup_keep"] = int(result["backup_keep"])
        result["backup_compression_level"] = int(result["backup_compression_level"])
        result["plugin_update_interval"] = int(result["plugin_update_interval"])
    except (TypeError, ValueError, OverflowError):
        raise ApiError("Server profile numeric settings are invalid")
    if not 10 <= result["stop_timeout"] <= 9999 or not 1 <= result["backup_keep"] <= 9999:
        raise ApiError("Server profile timeout or backup retention is outside the supported range")
    if (not 0 <= result["backup_compression_level"] <= 9 or
            not 15 <= result["plugin_update_interval"] <= 1440):
        raise ApiError("Server profile compression or update interval is outside the supported range")
    if result["backup_type"] not in BACKUP_TYPES:
        raise ApiError("Server profile backup type is invalid")
    if result["plugin_update_loader"] not in ("paper", "purpur", "spigot", "bukkit", "folia"):
        raise ApiError("Server profile plugin loader is invalid")
    if not valid_hhmm(result["backup_time"]) or not isinstance(result["restart_times"], list) or not all(
            valid_hhmm(item) for item in result["restart_times"]):
        raise ApiError("Server profile schedule times are invalid")
    if not isinstance(result["plugin_update_exclusions"], list) or not all(
            isinstance(item, str) and len(item) <= 128 for item in result["plugin_update_exclusions"]):
        raise ApiError("Server profile plugin exclusions are invalid")
    return {key: result[key] for key in SERVER_PROFILE_KEYS}


def server_profiles_load():
    with _profile_lock:
        try:
            with open(SERVER_PROFILES_PATH, encoding="utf-8") as stream:
                data = json.load(stream)
        except FileNotFoundError:
            current = load_cfg()
            data = {
                "active": current["active_server_profile"],
                "profiles": [{
                    "id": "default", "name": "Default",
                    "config": server_profile_config(current),
                }],
            }
            atomic_write_json(SERVER_PROFILES_PATH, data)
        except (OSError, ValueError) as e:
            raise ApiError(f"Could not read server profiles: {e}", 500)
        if not isinstance(data, dict) or not isinstance(data.get("profiles"), list):
            raise ApiError("Server profile data has an invalid format", 500)
        seen, profiles = set(), []
        for item in data["profiles"]:
            if not isinstance(item, dict):
                raise ApiError("Server profile data contains an invalid entry", 500)
            ident, name = item.get("id"), item.get("name")
            if (not isinstance(ident, str) or not re.fullmatch(r"default|[a-f0-9]{12}", ident) or
                    ident in seen or not isinstance(name, str) or not name.strip() or len(name) > 48):
                raise ApiError("Server profile metadata is invalid", 500)
            seen.add(ident)
            profiles.append({"id": ident, "name": name, "config": validate_server_profile_config(item.get("config"))})
        if not profiles:
            raise ApiError("At least one server profile must be configured", 500)
        data["profiles"] = profiles
        if data.get("active") not in seen:
            data["active"] = "default" if "default" in seen else profiles[0]["id"]
        return data


def server_profiles_save(data):
    atomic_write_json(SERVER_PROFILES_PATH, data)


def sync_active_server_profile(config):
    if not os.path.isfile(SERVER_PROFILES_PATH):
        return
    with _profile_lock:
        data = server_profiles_load()
        active = config.get("active_server_profile", data["active"])
        profile = next((item for item in data["profiles"] if item["id"] == active), None)
        if profile:
            profile["config"] = server_profile_config(config)
            data["active"] = active
            server_profiles_save(data)


def configure_server_profile_storage(profile_id):
    global REG_PATH, BACKUP_DIR, TASKS_PATH
    if profile_id == "default":
        REG_PATH, BACKUP_DIR, TASKS_PATH = LEGACY_REG_PATH, LEGACY_BACKUP_DIR, LEGACY_TASKS_PATH
    else:
        directory = server_dir()
        storage = os.path.join(directory, QUEUE_DIR)
        REG_PATH = os.path.join(storage, "installed.json")
        BACKUP_DIR = os.path.join(directory, "backups")
        TASKS_PATH = os.path.join(storage, "panel_tasks.json")
    if "bind_service_runtime" in globals():
        bind_service_runtime()


def initialize_server_profiles():
    config = load_cfg()
    data = server_profiles_load()
    active = config.get("active_server_profile", data["active"])
    profile = next((item for item in data["profiles"] if item["id"] == active), None)
    if not profile:
        profile = {"id": active, "name": "Server", "config": server_profile_config(config)}
        data["profiles"].append(profile)
    profile["config"] = server_profile_config(config)
    data["active"] = active
    server_profiles_save(data)
    configure_server_profile_storage(active)


def server_dir():
    d = load_cfg()["server_dir"]
    return os.path.abspath(d if os.path.isabs(d) else os.path.join(BASE, d))


def valid_hhmm(s):
    return isinstance(s, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s) is not None


def split_args(s):
    out = []
    for t in re.findall(r'"[^"]*"|\S+', s or ""):
        if len(t) > 1 and t[0] == '"' and t[-1] == '"':
            t = t[1:-1]
        out.append(t)
    return out


def build_cmd(c):
    return [c["java_path"] or "java", "-Xms" + c["xms"], "-Xmx" + c["xmx"]] + split_args(c["jvm_args"]) \
        + ["-jar", c["jar"]] + split_args(c["server_args"])


# ---------------------------------------------------------------- jobs (background tasks)
JOBS = collections.OrderedDict()
_jobs_lock = threading.Lock()
_job_n = 0
JOB_STORE_LIMIT = 200


def job_store_load():
    try:
        with open(PANEL_JOBS_PATH, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read background task history: {e}", 500)
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise ApiError("Background task history has an invalid format", 500)
    return data


def persist_job(job):
    entry = {key: job.get(key) for key in ("id", "title", "state", "progress", "message", "started", "finished")}
    with _state_file_lock:
        items = job_store_load()
        items = [item for item in items if item.get("id") != entry["id"]]
        items.append(entry)
        atomic_write_json(PANEL_JOBS_PATH, items[-JOB_STORE_LIMIT:])


def recover_panel_jobs():
    global _job_n
    with _state_file_lock:
        items = job_store_load()
        changed = False
        for item in items:
            ident = item.get("id")
            if not isinstance(ident, int):
                raise ApiError("Background task history contains an invalid task ID", 500)
            _job_n = max(_job_n, ident)
            if item.get("state") == "running":
                item["state"] = "error"
                item["message"] = "Panel restarted before this task finished; check its target state before retrying."
                item["finished"] = int(time.time())
                item["recovered"] = True
                changed = True
        with _jobs_lock:
            JOBS.clear()
            for item in items[-30:]:
                JOBS[item["id"]] = item
        if changed:
            atomic_write_json(PANEL_JOBS_PATH, items[-JOB_STORE_LIMIT:])


def run_job(title, fn, on_finish=None):
    global _job_n
    with _profile_lock:
        with _jobs_lock:
            _job_n += 1
            j = {"id": _job_n, "title": title, "state": "running", "progress": 0.0, "message": "",
                 "started": time.time()}
            JOBS[_job_n] = j
            while len(JOBS) > 30:
                JOBS.popitem(last=False)
        try:
            persist_job(j)
        except (OSError, ApiError) as e:
            with _jobs_lock:
                JOBS.pop(j["id"], None)
            raise ApiError(f"Could not persist background task state: {e}", 500)

    def work():
        try:
            j["message"] = fn(j) or "Done"
            j["progress"] = 1
            j["state"] = "done"
        except ApiError as e:
            j["message"], j["state"] = str(e), "error"
        except Exception as e:
            log_event(logging.ERROR, "background_task_failed", task=j["title"], error=str(e))
            _logger.exception("background_task_exception")
            j["message"], j["state"] = f"{type(e).__name__}: {e}", "error"
        finally:
            j["finalizing"] = True
            if on_finish:
                try:
                    on_finish(j)
                except Exception as e:
                    _logger.exception("background_task_finalize_failed")
                    SERVER.add(f"[panel] Could not finalize scheduled task '{title}': {e}")
            j.pop("finalizing", None)
            j["finished"] = int(time.time())
            try:
                persist_job(j)
            except (OSError, ApiError) as e:
                log_event(logging.ERROR, "background_task_state_persist_failed",
                          task=j["title"], error=str(e))
                SERVER.add(f"[panel] Could not persist background task result '{title}': {e}")

    try:
        threading.Thread(target=work, daemon=True).start()
    except RuntimeError as e:
        j["state"], j["message"], j["finished"] = "error", f"Could not start task: {e}", int(time.time())
        persist_job(j)
        raise ApiError(f"Could not start background task: {e}", 500)
    return j


# ---------------------------------------------------------------- web helpers
def http_json(url, data=None, method=None, timeout=25):
    headers = {"User-Agent": UA, "Accept": "application/json"}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    host = url.split("/")[2]
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise ApiError(f"{host} answered with HTTP {e.code}", 502)
    except urllib.error.URLError as e:
        raise ApiError(f"Could not reach {host}: {e.reason}", 502)
    except (OSError, ValueError) as e:
        raise ApiError(f"Request to {host} failed: {e}", 502)


def download(url, dest, job=None, sha=None, algo="sha256"):
    tmp = dest + ".part"
    h = hashlib.new(algo) if sha else None
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
            total, got = int(r.headers.get("Content-Length") or 0), 0
            while True:
                b = r.read(262144)
                if not b:
                    break
                f.write(b)
                got += len(b)
                if h:
                    h.update(b)
                if job is not None and total:
                    job["progress"] = got / total
    except urllib.error.HTTPError as e:
        raise ApiError(f"Download failed (HTTP {e.code})", 502)
    except (urllib.error.URLError, OSError) as e:
        raise ApiError(f"Download failed: {getattr(e, 'reason', e)}", 502)
    if h and h.hexdigest().lower() != sha.lower():
        os.remove(tmp)
        raise ApiError("Download was corrupted (checksum mismatch). Try again.")
    os.replace(tmp, dest)


# ---------------------------------------------------------------- files / paths
def safe_path(rel):
    base = os.path.realpath(server_dir())
    rel = (rel or "").replace("\\", "/").lstrip("/")
    p = os.path.realpath(os.path.join(base, rel))
    nb, np_ = os.path.normcase(base), os.path.normcase(p)
    if np_ != nb and not np_.startswith(nb + os.sep):
        raise ApiError("That path is outside the server folder", 403)
    return p


def rel_of(p):
    r = os.path.relpath(p, os.path.realpath(server_dir())).replace("\\", "/")
    return "" if r == "." else r


def valid_name(n):
    if not isinstance(n, str) or not n.strip() or n in (".", "..") or re.search(r'[\\/:*?"<>|\x00]', n):
        raise ApiError("That name is not valid")
    return n.strip()


def iter_files(root, skip=()):
    for dp, dn, fn in os.walk(root):
        at_root = os.path.normcase(dp) == os.path.normcase(root)
        if at_root and skip:
            dn[:] = [x for x in dn if x not in skip]
        for f in fn:
            if at_root and f in skip:
                continue
            yield os.path.join(dp, f)


def _make_writable(path):
    try:
        os.chmod(path, os.stat(path).st_mode | 0o200)
    except OSError:
        pass


def remove_path(path):
    """Delete a file or folder; clears the read-only flag first (Windows refuses to delete read-only files)."""
    def retry(func, target, exc_info):
        error = exc_info[1] if isinstance(exc_info, tuple) else exc_info
        if isinstance(error, PermissionError) and os.path.lexists(target):
            _make_writable(target)
            _make_writable(os.path.dirname(target))
            func(target)
        else:
            raise error
    if os.path.isdir(path) and not os.path.islink(path):
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=lambda f, t, e: retry(f, t, e))
        else:
            shutil.rmtree(path, onerror=retry)
        return
    try:
        os.remove(path)
    except PermissionError:
        _make_writable(path)
        os.remove(path)


def safe_extract(zpath, dest, job=None):
    dest = os.path.realpath(dest)
    with zipfile.ZipFile(zpath) as z:
        infos = z.infolist()
        for i, m in enumerate(infos):
            tp = os.path.realpath(os.path.join(dest, *m.filename.replace("\\", "/").split("/")))
            if os.path.normcase(tp) != os.path.normcase(dest) and not os.path.normcase(tp).startswith(os.path.normcase(dest) + os.sep):
                raise ApiError("The zip contains unsafe paths")
            if m.is_dir():
                os.makedirs(tp, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(tp), exist_ok=True)
            if os.path.isfile(tp) and not os.access(tp, os.W_OK):
                _make_writable(tp)
            with z.open(m) as src, open(tp, "wb") as out:
                shutil.copyfileobj(src, out)
            if job is not None:
                job["progress"] = (i + 1) / len(infos)


def eula_ok():
    try:
        with open(os.path.join(server_dir(), "eula.txt"), encoding="utf-8", errors="replace") as f:
            return re.search(r"^\s*eula\s*=\s*true", f.read(), re.I | re.M) is not None
    except OSError:
        return False


def props_path():
    return os.path.join(server_dir(), "server.properties")


def read_props():
    out = []
    try:
        with open(props_path(), encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.rstrip("\r\n")
                if ln.strip() and not ln.lstrip().startswith("#") and "=" in ln:
                    k, v = ln.split("=", 1)
                    out.append((k.strip(), v))
    except OSError:
        return None
    return out


def prop(key, default=""):
    for k, v in read_props() or []:
        if k == key:
            return v.strip()
    return default


def write_props(changes):
    with open(props_path(), encoding="utf-8", errors="replace", newline="") as f:
        lines = f.read().splitlines()
    done = set()
    for i, ln in enumerate(lines):
        if ln.strip() and not ln.lstrip().startswith("#") and "=" in ln:
            k = ln.split("=", 1)[0].strip()
            if k in changes:
                lines[i] = f"{k}={changes[k]}"
                done.add(k)
    lines += [f"{k}={v}" for k, v in changes.items() if k not in done]
    with open(props_path(), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


import discord_integration
from discord_integration import (
    EVENTS,
    DISCORD_DELIVERY_PATH,
    _discord_state_lock,
    _discord_worker_lock,
    discord_bot_start,
    discord_bot_status,
    discord_bot_stop,
    discord_delivery_load,
    discord_delivery_save,
    discord_target,
    discord_is_configured,
    discord_send,
    start_backup_progress,
    dispatch_discord_notifications,
    schedule_discord_dispatch,
    notify,
    notify_plugin_change,
)
import server_lifecycle
from server_lifecycle import (
    ANSI,
    RE_DONE,
    RE_JOIN,
    RE_LEAVE,
    RE_PLAYER_UUID,
    RE_VER,
    acquire_server_lock,
    release_server_lock,
    Server,
    SERVER,
    incident_recovery_suggestions,
    incident_timeline_load,
    incident_timeline_path,
    correlate_server_crashes,
    record_incident,
    detect_version,
    next_time,
    kill_tree,
    monitor,
)
import backup_management
from backup_management import (
    BACKUP_LOCK,
    SNAPSHOT_READY,
    backup_status,
    BACKUP_TYPES,
    BACKUP_SKIP,
    CONFIG_EXTENSIONS,
    backup_world_dirs,
    backup_files,
    backup_member_name,
    list_backups,
    make_backup,
)
import task_scheduler
from task_scheduler import (
    _AUTO_UPDATE_LOCK,
    TASKS_PATH,
    _task_lock,
    _scheduled_running,
    task_store_load,
    task_store_save,
    task_next_window,
    task_rule_matches,
    execute_panel_task,
    finish_scheduled_task,
    launch_auto_plugin_check,
    launch_scheduled_task,
    run_scheduled_tasks,
    restart_sequence,
    scheduler,
)
TASKS_PATH = LEGACY_TASKS_PATH
import plugin_management
from plugin_management import (
    vkey,
    jar_versions,
    jar_install,
    LOADERS,
    _reg_lock,
    reg_load,
    reg_save,
    _plugin_state_lock,
    PLUGIN_STATE_PATH,
    plugin_state_path,
    plugin_state_load,
    plugin_state_save,
    plugin_history_add,
    is_within_path,
    plugin_config_root,
    plugin_config_path,
    validate_plugin_config,
    type_dir,
    sha512_file,
    mr_pick,
    QUEUE_DIR,
    QUEUE_TYPES,
    queue_root,
    queue_load,
    queue_save,
    temp_jar_path,
    discard,
    jar_id,
    plugin_jar_details,
    backup_plugin_before_update,
    base_name,
    old_files,
    _history_lock,
    update_history,
    save_update_history,
    startup_transaction_path,
    save_startup_transaction,
    load_startup_transaction,
    clear_startup_transaction,
    recover_startup_updates,
    swap_jar,
    queue_drop,
    should_queue,
    commit_jar,
    apply_queue,
    mr_install_version,
    mr_install,
    mr_files,
)
# ---------------------------------------------------------------- http layer
ROUTES, OPEN = {}, set()
SESSIONS, FAILS = {}, {}
_session_lock = threading.RLock()
_auth_lock = threading.Lock()
SETUP_CODE = secrets.token_hex(6)
MIME = {".js": "application/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


class HttpResponse:
    def __init__(self, body, content_type, status=200):
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.content_type = content_type
        self.status = status


def route(method, path, open=False, raw=False):
    def deco(fn):
        fn.raw = raw
        ROUTES[(method, path)] = fn
        if open:
            OPEN.add(path)
        return fn
    return deco


def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200000).hex()


def set_password(pw):
    c = load_cfg()
    c["pw_salt"] = secrets.token_hex(16)
    c["pw_hash"] = hash_pw(pw, c["pw_salt"])
    save_cfg(c)
    with _session_lock:
        SESSIONS.clear()


def new_session(h, name="owner"):
    tok = secrets.token_urlsafe(32)
    now = time.time()
    timeout = int(load_cfg().get("session_timeout_minutes", 120)) * 60
    with _session_lock:
        SESSIONS[tok] = {
            "id": hashlib.sha256(tok.encode("ascii")).hexdigest()[:16],
            "name": name, "created": now, "last_seen": now, "expires": now + timeout,
            "ip": h.client_address[0], "user_agent": h.headers.get("User-Agent", "")[:240],
            "csrf": secrets.token_urlsafe(32),
        }
    h.session_token = tok
    secure = "; Secure" if isinstance(getattr(h, "connection", None), ssl.SSLSocket) else ""
    h.set_cookie = f"mcp_session={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={timeout}{secure}"


def expire_sessions():
    timeout = int(load_cfg().get("session_timeout_minutes", 120)) * 60
    now = time.time()
    with _session_lock:
        expired = [
            token for token, session in SESSIONS.items()
            if now - session.get("last_seen", session.get("expires", 0)) >= timeout
        ]
        for token in expired:
            SESSIONS.pop(token, None)


def drain(h):
    n = int(h.headers.get("Content-Length") or 0)
    while n > 0:
        chunk = h.rfile.read(min(1 << 20, n))
        if not chunk:
            break
        n -= len(chunk)
    h._body_read = True


def send_stream(h, fobj, size, name):
    h.send_response(200)
    h.send_header("Content-Type", "application/octet-stream")
    h.send_header("Content-Length", str(size))
    ascii_name = re.sub(r'[^\w.\- ]', "_", name)
    h.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(name)}")
    h.end_headers()
    try:
        while True:
            chunk = fobj.read(1 << 20)
            if not chunk:
                break
            h.wfile.write(chunk)
    finally:
        fobj.close()


class Handler(BaseHTTPRequestHandler):
    server_version = "CherryServerPanel/" + VERSION
    set_cookie = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.set_cookie:
            self.send_header("Set-Cookie", self.set_cookie)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data).encode())

    def _user(self):
        """(name, role) of the logged-in user, or None."""
        m = re.search(r"(?:^|;\s*)mcp_session=([\w\-]+)", self.headers.get("Cookie", ""))
        token = m.group(1) if m else ""
        if not token:
            auth = self.headers.get("Authorization", "")
            match = re.fullmatch(r"Bearer\s+([A-Za-z0-9_-]{32,100})", auth, re.I)
            if not match:
                return None
            digest = hashlib.sha256(match.group(1).encode("ascii")).hexdigest()
            config = load_cfg()
            api_token = next((item for item in config["api_tokens"]
                              if hmac.compare_digest(item["hash"], digest)), None)
            if not api_token:
                return None
            self.api_authenticated = True
            self.api_token_id = api_token["id"]
            self.api_permissions = set(api_token["permissions"])
            return "owner", "api"
        now = time.time()
        config = load_cfg()
        timeout = config["session_timeout_minutes"] * 60
        with _session_lock:
            session = SESSIONS.get(token)
            if not session or now - session["last_seen"] >= timeout:
                SESSIONS.pop(token, None)
                return None
            name = session["name"]
            session["last_seen"] = now
            session["expires"] = now + timeout
            self.session_token = token
            self.set_cookie = (
                f"mcp_session={token}; HttpOnly; SameSite=Strict; Path=/; "
                f"Max-Age={timeout}"
                + ("; Secure" if isinstance(getattr(self, "connection", None), ssl.SSLSocket) else "")
            )
        if name == "owner":
            return name, "owner"
        u = config["users"].get(name)
        if not u or u.get("disabled"):
            with _session_lock:
                SESSIONS.pop(token, None)
            self.set_cookie = "mcp_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
            return None
        return name, u["role"]

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _static(self, path):
        path = "/index.html" if path == "/" else "/status.html" if path == "/status" else path
        root = os.path.realpath(STATIC)
        p = os.path.realpath(os.path.join(root, path.lstrip("/")))
        if not p.startswith(root + os.sep) or not os.path.isfile(p):
            return self._send(404, b"Not found", "text/plain")
        ctype = MIME.get(os.path.splitext(p)[1].lower(), "application/octet-stream")
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        with open(p, "rb") as f:
            self._send(200, f.read(), ctype)

    def _dispatch(self, method):
        self._body_read = False
        self.set_cookie = None
        self.session_token = ""
        self.user_name = ""
        self.role = ""
        self.api_authenticated = False
        self.api_permissions = set()
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
        try:
            if not u.path.startswith("/api/"):
                return self._static(u.path)
            origin = self.headers.get("Origin")
            if method == "POST" and origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"):
                raise ApiError("Cross-site request blocked", 403)
            fn = ROUTES.get((method, u.path))
            if not fn:
                raise ApiError("Not found", 404)
            session_token = getattr(self, "session_token", "")
            if u.path not in OPEN:
                user = self._user()
                if not user:
                    raise ApiError("Please log in", 401)
                session_token = self.session_token
                self.role = user[1]
                self.user_name = user[0]
                if self.api_authenticated:
                    permission = required_permission(method, u.path)
                    if (u.path.startswith(("/api/auth/", "/api/users", "/api/roles", "/api/sessions")) or
                            permission is None or permission not in self.api_permissions):
                        raise ApiError("The API token doesn't allow that operation", 403)
                elif user[1] != "owner":
                    if (u.path.startswith(("/api/users", "/api/roles")) or
                            u.path == "/api/sessions" or
                            not has_permission(user[0], required_permission(method, u.path))):
                        raise ApiError("Your role doesn't allow that", 403)
            elif u.path == "/api/auth/logout":
                open_user = self._user()
                if open_user:
                    self.user_name = open_user[0]
                session_token = getattr(self, "session_token", "")
            if method == "POST" and session_token and u.path not in ("/api/auth/login", "/api/auth/setup"):
                with _session_lock:
                    session = SESSIONS.get(session_token)
                    csrf = session.get("csrf", "") if session else ""
                supplied = self.headers.get("X-CSRF-Token", "")
                if not csrf or not hmac.compare_digest(csrf, supplied):
                    raise ApiError("Request verification failed. Refresh the page and try again.", 403)
            body = {}
            if method == "POST" and not fn.raw:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 20 * 1024 * 1024:
                    raise ApiError("Request too large", 413)
                raw = self.rfile.read(n) if n else b""
                self._body_read = True
                body = json.loads(raw) if raw else {}
            res = fn(self, q, body)
            if method == "POST" and getattr(self, "user_name", "") and u.path not in (
                    "/api/auth/login", "/api/auth/setup"):
                record_audit("action", f"{method} {u.path}", actor=self.user_name,
                             ip=self.client_address[0])
            if res is not None:
                if isinstance(res, HttpResponse):
                    self._send(res.status, res.body, res.content_type)
                else:
                    self._json(res)
        except ApiError as e:
            if getattr(self, "user_name", ""):
                record_audit("denied", f"{method} {u.path}: {e}", actor=self.user_name,
                             ip=self.client_address[0])
            if method == "POST" and not self._body_read:
                drain(self)
            self._json({"error": str(e)}, e.code)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except OSError as e:
            log_event(logging.ERROR, "api_file_error", method=method, path=u.path,
                      error=e.strerror or str(e))
            if method == "POST" and not self._body_read:
                drain(self)
            self._json({"error": f"File error: {e.strerror or e}"}, 400)
        except Exception:
            _logger.exception("api_request_failed", extra={
                "event_name": "api_request_failed",
                "event_fields": {"method": method, "path": u.path},
            })
            try:
                if method == "POST" and not self._body_read:
                    drain(self)
                self._json({"error": "Internal server error. Check the panel log for details."}, 500)
            except Exception:
                pass


# What non-owners may call. Anything not listed is owner only.
_VIEW = {("GET", "/api/status"), ("GET", "/api/metrics"), ("GET", "/api/metrics/prometheus")}
ROLE_ACCESS = {"viewer": _VIEW,
               "moderator": _VIEW | {("GET", "/api/console"), ("GET", "/api/console/download"), ("POST", "/api/power"),
                                     ("GET", "/api/players"), ("POST", "/api/players")}}


def required_permission(method, path):
    if path in ("/api/status", "/api/metrics", "/api/activity", "/api/search") or path.startswith("/api/metrics/"):
        return "overview"
    if path == "/api/diagnostics" or path.startswith("/api/servers"):
        return "settings"
    if path.startswith("/api/auth/") or path == "/api/preferences":
        return "account"
    if path.startswith("/api/audit") or path == "/api/sessions":
        return "audit"
    if path in ("/api/console", "/api/console/download"):
        return "console_read"
    if path == "/api/command":
        return "console_command"
    if path in ("/api/power", "/api/eula"):
        return "server_power"
    if path.startswith("/api/players"):
        return "players"
    if path.startswith("/api/files/"):
        return "files"
    if path.startswith("/api/queue") or path.startswith("/api/mr/"):
        return "plugins"
    if path == "/api/backups" or path.startswith("/api/backups/"):
        return "backups"
    if path.startswith("/api/tasks"):
        return "tasks"
    if path.startswith("/api/users") or path.startswith("/api/roles"):
        return "users"
    if path.startswith("/api/discord"):
        return "discord"
    if path in ("/api/theme", "/api/custom"):
        return "customization"
    if path in ("/api/settings", "/api/properties") or path.startswith(
            ("/api/java", "/api/jar/", "/api/update/", "/api/fs/", "/api/server/")):
        return "settings"
    return None


def user_permissions(name):
    if name == "owner":
        return list(PERMISSIONS) + ["account"]
    c = load_cfg()
    user = c.get("users", {}).get(name, {})
    role = c.get("roles", {}).get(user.get("role"), {})
    return list(role.get("permissions", [])) + ["account"]


def has_permission(name, permission):
    return permission is not None and permission in user_permissions(name)


def totp_code(secret, timestamp=None):
    try:
        key = base64.b32decode(secret.upper() + "=" * ((8 - len(secret) % 8) % 8))
    except (ValueError, TypeError):
        return ""
    counter = int((time.time() if timestamp is None else timestamp) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 15
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7fffffff
    return f"{value % 1000000:06d}"


def verify_totp(secret, token, timestamp=None):
    if not isinstance(token, str) or not re.fullmatch(r"\d{6}", token):
        return False
    now = time.time() if timestamp is None else timestamp
    return any(hmac.compare_digest(totp_code(secret, now + drift * 30), token) for drift in (-1, 0, 1))


def verify_second_factor(account, token):
    secret = account.get("totp_secret", "")
    if verify_totp(secret, token):
        return True, False
    recovery = account.get("recovery_codes", [])
    for index, item in enumerate(recovery):
        salt = item.get("salt", "")
        try:
            candidate = hash_pw(token, salt)
        except (ValueError, TypeError):
            continue
        if token and hmac.compare_digest(candidate, item.get("hash", "")):
            recovery.pop(index)
            return True, True
    return False, False


def check_login_limit(ip):
    with _auth_lock:
        _, until = FAILS.get(ip, (0, 0))
        if until > time.time():
            raise ApiError("Too many wrong passwords. Try again in a few minutes.", 429)


def record_login_failure(ip, name, event="login_failed", delay=True):
    with _auth_lock:
        count, _ = FAILS.get(ip, (0, 0))
        count += 1
        until = time.time() + 300 if count >= 8 else 0
        FAILS[ip] = (count, until)
        if len(FAILS) > 10000:
            for address, (_, expiry) in list(FAILS.items()):
                if expiry and expiry <= time.time():
                    FAILS.pop(address, None)
            while len(FAILS) > 10000:
                FAILS.pop(next(iter(FAILS)))
    record_audit(event, f"Failed login for {name}", actor=name, ip=ip)
    if delay:
        time.sleep(1)


# ---- auth
@route("GET", "/api/auth/state", open=True)
def r_auth_state(h, q, b):
    user = h._user()
    name = user[0] if user else ""
    role = user[1] if user else ""
    with _session_lock:
        session = SESSIONS.get(getattr(h, "session_token", ""))
        csrf = session.get("csrf", "") if session else ""
    config = load_cfg()
    account = config.get("users", {}).get(name, {}) if name != "owner" else config
    return {"setup": not config["pw_hash"], "logged_in": bool(user), "username": name,
            "role": role, "permissions": sorted(h.api_permissions) if getattr(h, "api_authenticated", False)
            else user_permissions(name) if user else [],
            "csrf": csrf, "totp_enabled": bool(account.get("totp_secret")),
            "version": VERSION}


@route("POST", "/api/auth/setup", open=True)
def r_setup(h, q, b):
    if load_cfg()["pw_hash"]:
        raise ApiError("A password is already set", 409)
    if not hmac.compare_digest(str(b.get("code", "")).strip(), SETUP_CODE):
        raise ApiError("Wrong setup code. It is printed in the terminal window where the panel is running.", 403)
    pw = str(b.get("password", ""))
    if len(pw) < 12:
        raise ApiError("Use at least 12 characters for a new password")
    set_password(pw)
    new_session(h)
    return {"ok": True}


@route("POST", "/api/auth/login", open=True)
def r_login(h, q, b):
    ip = h.client_address[0]
    check_login_limit(ip)
    c = load_cfg()
    name = str(b.get("username", "")).strip().lower() or "owner"
    u = c if name == "owner" else c["users"].get(name)
    salt = u.get("pw_salt") if u and u.get("pw_salt") else "00" * 16
    candidate = hash_pw(str(b.get("password", "")), salt)
    if u and u.get("pw_hash") and hmac.compare_digest(candidate, u["pw_hash"]):
        if u.get("disabled"):
            record_login_failure(ip, name)
            raise ApiError("Wrong username or password", 403)
        if u.get("totp_secret"):
            token = str(b.get("totp", "")).strip()
            valid, consumed_recovery = verify_second_factor(u, token)
            if not valid:
                record_login_failure(ip, name, "login_failed_2fa")
                raise ApiError("Enter a valid authenticator or recovery code", 428)
            if consumed_recovery:
                if name != "owner":
                    c["users"][name] = u
                save_cfg(c)
        with _auth_lock:
            FAILS.pop(ip, None)
        new_session(h, name)
        record_audit("login", "Successful login", actor=name, ip=ip)
        return {"ok": True}
    record_login_failure(ip, name)
    raise ApiError("Wrong username or password", 403)


@route("POST", "/api/auth/logout", open=True)
def r_logout(h, q, b):
    m = re.search(r"mcp_session=([\w\-]+)", h.headers.get("Cookie", ""))
    if m:
        with _session_lock:
            SESSIONS.pop(m.group(1), None)
    h.set_cookie = "mcp_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
    record_audit("logout", "Logged out", actor=getattr(h, "user_name", "owner"),
                 ip=h.client_address[0])
    return {"ok": True}


@route("POST", "/api/auth/password")
def r_password(h, q, b):
    c = load_cfg()
    name = getattr(h, "user_name", "owner")
    account = c if name == "owner" else c["users"].get(name, {})
    if not account.get("pw_hash") or not hmac.compare_digest(
            hash_pw(str(b.get("old", "")), account["pw_salt"]), account["pw_hash"]):
        raise ApiError("Current password is wrong", 403)
    if account.get("totp_secret"):
        valid, consumed = verify_second_factor(account, str(b.get("totp", "")).strip())
        if not valid:
            raise ApiError("Enter a valid authenticator or recovery code", 403)
        if consumed:
            if name != "owner":
                c["users"][name] = account
            save_cfg(c)
    new_password = str(b.get("new", ""))
    if len(new_password) < 12:
        raise ApiError("Use at least 12 characters for a new password")
    if name == "owner":
        set_password(new_password)
    else:
        account["pw_salt"] = secrets.token_hex(16)
        account["pw_hash"] = hash_pw(new_password, account["pw_salt"])
        c["users"][name] = account
        save_cfg(c)
        with _session_lock:
            for token, session in list(SESSIONS.items()):
                if session["name"] == name:
                    SESSIONS.pop(token, None)
    new_session(h, name)
    with _session_lock:
        csrf = SESSIONS[h.session_token]["csrf"]
    return {"ok": True, "csrf": csrf}


def _account(config, name):
    if name == "owner":
        return config
    user = config.get("users", {}).get(name)
    if not user or user.get("disabled"):
        raise ApiError("Account not found or disabled", 404)
    return user


@route("POST", "/api/auth/totp")
def r_totp(h, q, b):
    config = load_cfg()
    name = getattr(h, "user_name", "owner")
    account = _account(config, name)
    action = b.get("action")
    password = str(b.get("password", ""))
    if not hmac.compare_digest(hash_pw(password, account["pw_salt"]), account["pw_hash"]):
        raise ApiError("Current password is wrong", 403)
    if action == "start":
        if account.get("totp_secret"):
            raise ApiError("Two-factor authentication is already enabled")
        secret = base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")
        account["totp_pending_secret"] = secret
        if name != "owner":
            config["users"][name] = account
        save_cfg(config)
        label = urllib.parse.quote("Cherry Server Panel:" + name)
        issuer = urllib.parse.quote("Cherry Server Panel")
        uri = f"otpauth://totp/{label}?secret={secret}&issuer={issuer}&period=30&digits=6"
        return {"secret": secret, "uri": uri}
    if action == "enable":
        secret = account.get("totp_pending_secret", "")
        if not secret or not verify_totp(secret, str(b.get("code", ""))):
            raise ApiError("Enter the current six-digit code to confirm setup")
        recovery_codes = [secrets.token_hex(4).upper() for _ in range(8)]
        account["totp_secret"] = secret
        account.pop("totp_pending_secret", None)
        account["recovery_codes"] = []
        for code in recovery_codes:
            salt = secrets.token_hex(16)
            account["recovery_codes"].append({"salt": salt, "hash": hash_pw(code, salt)})
        if name == "owner":
            config.update(account)
        else:
            config["users"][name] = account
        save_cfg(config)
        return {"ok": True, "recovery_codes": recovery_codes}
    if action == "disable":
        valid, consumed = verify_second_factor(account, str(b.get("code", "")).strip())
        if not account.get("totp_secret") or not valid:
            raise ApiError("Enter a valid authenticator or recovery code to disable two-factor authentication")
        account.pop("totp_secret", None)
        account.pop("totp_pending_secret", None)
        account.pop("recovery_codes", None)
        if name == "owner":
            config.pop("totp_secret", None)
            config.pop("totp_pending_secret", None)
            config.pop("recovery_codes", None)
        else:
            config["users"][name] = account
        save_cfg(config)
        return {"ok": True}
    raise ApiError("Choose start, enable or disable")


def require_owner(h, operation):
    if getattr(h, "role", "") != "owner" or getattr(h, "api_authenticated", False):
        raise ApiError(f"Only the panel owner can {operation}", 403)


@route("GET", "/api/auth/api-tokens")
def api_tokens_get(h, q, b):
    require_owner(h, "manage API tokens")
    tokens = load_cfg().get("api_tokens", [])
    return {"items": [{"id": item["id"], "name": item["name"],
                       "permissions": item["permissions"], "created": item["created"]}
                      for item in tokens],
            "permissions": list(API_TOKEN_PERMISSIONS)}


@route("POST", "/api/auth/api-tokens")
def api_tokens_post(h, q, b):
    require_owner(h, "manage API tokens")
    config = load_cfg()
    action = b.get("action", "create")
    if action == "revoke":
        ident = str(b.get("id", ""))
        tokens = [item for item in config["api_tokens"] if item["id"] != ident]
        if len(tokens) == len(config["api_tokens"]):
            raise ApiError("API token not found", 404)
        config["api_tokens"] = tokens
        save_cfg(config)
        return {"ok": True}
    if action != "create":
        raise ApiError("Choose create or revoke")
    if len(config["api_tokens"]) >= 20:
        raise ApiError("The limit of 20 API tokens has been reached", 409)
    name = str(b.get("name", "")).strip()
    permissions = b.get("permissions")
    if not name or len(name) > 48:
        raise ApiError("API token name must be 1-48 characters")
    if (not isinstance(permissions, list) or not permissions or
            not all(isinstance(item, str) and item in API_TOKEN_PERMISSIONS for item in permissions)):
        raise ApiError("Choose one or more valid API token permissions")
    token = "csp_" + secrets.token_urlsafe(32)
    item = {
        "id": uuid.uuid4().hex[:12], "name": name,
        "hash": hashlib.sha256(token.encode("ascii")).hexdigest(),
        "permissions": list(dict.fromkeys(permissions)), "created": int(time.time()),
    }
    config["api_tokens"].append(item)
    save_cfg(config)
    return {"ok": True, "token": token, "item": {
        "id": item["id"], "name": name, "permissions": item["permissions"], "created": item["created"],
    }}


_api_tokens_post_unlocked = api_tokens_post


@route("POST", "/api/auth/api-tokens")
def api_tokens_post(h, q, b):
    with _cfg_lock:
        return _api_tokens_post_unlocked(h, q, b)


@route("POST", "/api/auth/sessions")
def r_sessions_revoke_others(h, q, b):
    name = getattr(h, "user_name", "owner")
    current = getattr(h, "session_token", "")
    with _session_lock:
        removed = 0
        for token, session in list(SESSIONS.items()):
            if session["name"] == name and token != current:
                SESSIONS.pop(token, None)
                removed += 1
    return {"ok": True, "revoked": removed}


@route("GET", "/api/auth/sessions")
def r_my_sessions(h, q, b):
    expire_sessions()
    name = getattr(h, "user_name", "owner")
    current = getattr(h, "session_token", "")
    with _session_lock:
        items = [{"id": item["id"], "name": item["name"], "ip": item["ip"],
                  "user_agent": item["user_agent"], "created": int(item["created"]),
                  "last_seen": int(item["last_seen"]), "current": token == current}
                 for token, item in SESSIONS.items() if item["name"] == name]
    return {"items": items}


@route("GET", "/api/sessions")
def r_sessions(h, q, b):
    expire_sessions()
    with _session_lock:
        sessions = [{"id": item["id"], "name": item["name"], "ip": item["ip"],
                     "user_agent": item["user_agent"], "created": int(item["created"]),
                     "last_seen": int(item["last_seen"]), "current": token == getattr(h, "session_token", "")}
                    for token, item in SESSIONS.items()
                    if getattr(h, "role", "") == "owner" or item["name"] == getattr(h, "user_name", "")]
    return {"items": sessions}


@route("POST", "/api/sessions")
def r_session_revoke(h, q, b):
    session_id = str(b.get("id", ""))
    if not re.fullmatch(r"[a-f0-9]{16}", session_id):
        raise ApiError("Invalid session identifier")
    if getattr(h, "role", "") != "owner":
        raise ApiError("Only the owner can revoke other administrator sessions", 403)
    with _session_lock:
        token = next((token for token, item in SESSIONS.items() if item["id"] == session_id), None)
        if token:
            SESSIONS.pop(token, None)
    if not token:
        raise ApiError("Session not found", 404)
    return {"ok": True}


DASHBOARD_WIDGETS = (
    "join_address", "players", "health", "resources", "performance", "automation",
    "quick_actions", "activity", "updates", "backups",
)


@route("GET", "/api/preferences")
def preferences_get(h, q, b):
    config = load_cfg()
    name = getattr(h, "user_name", "owner")
    if name == "owner":
        preferences = config.get("owner_dashboard", {})
    else:
        preferences = config.get("users", {}).get(name, {}).get("dashboard", {})
    widgets = preferences.get("widgets", list(DASHBOARD_WIDGETS))
    if not isinstance(widgets, list):
        widgets = list(DASHBOARD_WIDGETS)
    return {"widgets": [item for item in widgets if item in DASHBOARD_WIDGETS],
            "date_time_format": config["date_time_format"],
            "thresholds": config["dashboard_thresholds"]}


@route("POST", "/api/preferences")
def preferences_save(h, q, b):
    config = load_cfg()
    name = getattr(h, "user_name", "owner")
    account = _account(config, name)
    if "widgets" in b:
        widgets = b["widgets"]
        if not isinstance(widgets, list) or not all(item in DASHBOARD_WIDGETS for item in widgets):
            raise ApiError("Choose valid dashboard widgets")
        widgets = list(dict.fromkeys(widgets))
        if name == "owner":
            config["owner_dashboard"] = {**config.get("owner_dashboard", {}), "widgets": widgets}
        else:
            account["dashboard"] = {"widgets": widgets}
            config["users"][name] = account
    if b.get("read_activity"):
        if name == "owner":
            config["owner_dashboard"] = {
                **config.get("owner_dashboard", {}), "activity_read_at": int(time.time()),
            }
        else:
            account["activity_read_at"] = int(time.time())
            config["users"][name] = account
    save_cfg(config)
    return {"ok": True}


@route("GET", "/api/activity")
def activity_get(h, q, b):
    entries = audit_entries(50)
    name = getattr(h, "user_name", "owner")
    config = load_cfg()
    account = config.get("users", {}).get(name, {}) if name != "owner" else config.get("owner_dashboard", {})
    read_at = int(account.get("activity_read_at", 0))
    return {"items": [{"id": item["id"], "time": item["time"], "event": item["event"],
                       "message": item["message"], "actor": item["actor"]}
                      for item in entries],
            "unread": sum(1 for item in entries if item["time"] > read_at)}


@route("GET", "/api/audit")
def audit_get(h, q, b):
    return {"items": audit_entries(q.get("limit", 100))}


@route("GET", "/api/search")
def global_search(h, q, b):
    query = str(q.get("q", "")).strip()
    if not 2 <= len(query) <= 80:
        raise ApiError("Search terms must be 2-80 characters")
    needle = query.casefold()
    name = getattr(h, "user_name", "owner")
    permissions = set(user_permissions(name))
    pages = [
        ("overview", "Overview"), ("console", "Console"), ("players", "Players"),
        ("files", "Files"), ("plugins", "Plugins & mods"), ("backups", "Backups"),
        ("schedule", "Schedule"), ("tasks", "Task scheduler"), ("settings", "Settings"),
        ("users", "Users"), ("discord", "Discord"), ("custom", "Customization"),
        ("security", "Security"),
    ]
    page_permissions = {
        "overview": "overview", "console": "console_read", "players": "players",
        "files": "files", "plugins": "plugins", "backups": "backups",
        "schedule": "settings", "tasks": "tasks", "settings": "settings",
        "users": "users", "discord": "discord", "custom": "customization", "security": "account",
    }
    results = [{"kind": "Page", "label": label, "href": "#" + page}
               for page, label in pages if needle in label.casefold() and
               (name == "owner" or page != "users" and page_permissions[page] in permissions)]
    if "files" in permissions:
        try:
            files = f_search(h, {"q": query, "path": ""}, {}).get("items", [])
            results.extend({"kind": "File", "label": item["path"], "href": "#files",
                            "detail": "Folder" if item["dir"] else f'{item["size"]} bytes'}
                           for item in files[:8])
        except ApiError as e:
            if e.code != 404:
                raise
    if "plugins" in permissions or name == "owner":
        for plugin_type in ("plugin", "mod", "datapack"):
            directory = type_dir(plugin_type)
            if not os.path.isdir(directory):
                continue
            for entry in os.scandir(directory):
                if entry.is_file() and needle in entry.name.casefold():
                    results.append({"kind": "Plugin", "label": entry.name, "href": "#plugins"})
                    if len(results) >= 30:
                        break
            if len(results) >= 30:
                break
    if "players" in permissions or name == "owner":
        data = player_store_load()
        for player in data["profiles"].values():
            player_name = player.get("name", "")
            if needle in player_name.casefold() or needle in str(player.get("uuid", "")).casefold():
                results.append({"kind": "Player", "label": player_name, "detail": player.get("uuid", ""),
                                "href": "#players"})
                if len(results) >= 30:
                    break
    if "backups" in permissions or name == "owner":
        if os.path.isdir(BACKUP_DIR):
            for entry in os.scandir(BACKUP_DIR):
                if entry.is_file() and needle in entry.name.casefold():
                    results.append({"kind": "Backup", "label": entry.name, "href": "#backups"})
                    if len(results) >= 30:
                        break
    return {"items": results[:30]}


# ---- status / power / console
@route("GET", "/api/status")
def r_status(h, q, b):
    return SERVER.info()


@route("POST", "/api/power")
def r_power(h, q, b):
    a = b.get("action")
    if SERVER.restart_active and a != "restart":
        raise ApiError("Wait for the current restart to finish before changing server power state.", 409)
    if a == "kill" and h.role != "owner":
        raise ApiError("Only the owner can force-kill", 403)
    if a == "start":
        SERVER.start()
    elif a == "stop":
        SERVER.stop()
    elif a == "restart":
        SERVER.restart()
    elif a == "kill":
        SERVER.kill()
    else:
        raise ApiError("Unknown action")
    return {"ok": True}


@route("GET", "/api/console")
def r_console(h, q, b):
    return SERVER.console(int(q.get("since", 0) or 0))

@route("GET", "/api/console/download")
def r_console_download(h, q, b):
    log_dir = os.path.join(server_dir(), "logs")
    tmp = tempfile.TemporaryFile()
    files = []
    try:
        files = [os.path.join(log_dir, name) for name in os.listdir(log_dir)
                 if name.lower().endswith((".log", ".log.gz", ".gz")) and
                 os.path.isfile(os.path.join(log_dir, name))]
    except FileNotFoundError:
        pass
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.write(path, os.path.basename(path))
        if not files:
            archive.writestr("console.txt", "\n".join(line for _, line in SERVER.lines_since(0)))
    size = tmp.tell()
    tmp.seek(0)
    send_stream(h, tmp, size, "server-logs.zip")

@route("GET", "/api/metrics")
def r_metrics(h, q, b):
    return {"items": SERVER.metrics_history()}


@route("GET", "/api/metrics/prometheus")
def r_prometheus_metrics(h, q, b):
    status = SERVER.info()
    correlation = correlate_server_crashes()
    metrics = [
        ("cherry_server_up", "Whether the Minecraft server is online.", int(status["state"] == "online")),
        ("cherry_server_players_online", "Number of online players.", len(status["players"])),
        ("cherry_server_uptime_seconds", "Minecraft server uptime in seconds.", status["uptime"]),
        ("cherry_server_updates_available", "Number of available plugin updates.", status["plugin_update_available"]),
        ("cherry_server_updates_queued", "Number of queued content updates.", status["queued"]),
        ("cherry_server_backup_running", "Whether a backup is running.", int(status["backup_running"])),
        ("cherry_server_cpu_percent", "Minecraft server process CPU usage percentage.", status.get("cpu")),
        ("cherry_server_memory_bytes", "Minecraft server process resident memory in bytes.",
         status["ram"] * 1048576 if status.get("ram") is not None else None),
        ("cherry_server_java_heap_used_bytes", "Java heap used in bytes.",
         status["heap_used"] * 1048576 if status.get("heap_used") is not None else None),
        ("cherry_server_tps", "Minecraft server TPS over the last minute.",
         status["tps"][0] if status.get("tps") else None),
        ("cherry_server_mspt", "Minecraft server median MSPT.", status.get("mspt")),
        ("cherry_server_disk_free_bytes", "Free bytes on the server disk.",
         status["disk_free"] * 1048576 if status.get("disk_free") is not None else None),
        ("cherry_server_crashes_10m", "Unexpected server exits in the last ten minutes.", correlation["count"]),
    ]
    lines = []
    for name, description, value in metrics:
        if value is None:
            continue
        lines.extend((f"# HELP {name} {description}", f"# TYPE {name} gauge",
                      f"{name} {format(value, '.6g')}"))
    return HttpResponse("\n".join(lines) + "\n", "text/plain; version=0.0.4; charset=utf-8")


@route("POST", "/api/command")
def r_command(h, q, b):
    cmd = str(b.get("command", "")).strip().lstrip("/")
    if not cmd or "\n" in cmd:
        raise ApiError("Type a command first")
    SERVER.send(cmd)
    return {"ok": True}


@route("POST", "/api/eula")
def r_eula(h, q, b):
    os.makedirs(server_dir(), exist_ok=True)
    with open(os.path.join(server_dir(), "eula.txt"), "w", encoding="utf-8") as f:
        f.write("# Accepted via Cherry Server Panel\n# https://aka.ms/MinecraftEULA\neula=true\n")
    return {"ok": True}


def server_profile_path(config):
    value = config["server_dir"]
    return os.path.realpath(value if os.path.isabs(value) else os.path.join(BASE, value))


def server_profile_view(profile, active_id):
    config = profile["config"]
    directory = server_profile_path(config)
    queue_path = os.path.join(directory, QUEUE_DIR, "queue.json")
    try:
        with open(queue_path, encoding="utf-8") as stream:
            queued = len(json.load(stream))
    except FileNotFoundError:
        queued = 0
    except (OSError, ValueError, TypeError) as e:
        raise ApiError(f"Could not inspect update queue for {profile['name']}: {e}", 500)
    backup_dir = LEGACY_BACKUP_DIR if profile["id"] == "default" else os.path.join(directory, "backups")
    try:
        backups = sum(1 for name in os.listdir(backup_dir) if name.lower().endswith(".zip"))
    except FileNotFoundError:
        backups = 0
    except OSError as e:
        raise ApiError(f"Could not inspect backups for {profile['name']}: {e}", 500)
    current = profile["id"] == active_id
    return {
        "id": profile["id"], "name": profile["name"], "active": current,
        "server_dir": directory, "exists": os.path.isdir(directory),
        "queued": queued, "backups": backups,
        "state": SERVER.state if current else "inactive",
    }


def reset_server_for_profile():
    with SERVER.lock:
        SERVER.proc = None
        SERVER.state, SERVER.started = "offline", None
        SERVER.restart_active, SERVER.restart_progress = False, ""
        SERVER.startup_diagnostic = "Server profile switched; start the selected server when ready."
        SERVER.players.clear()
        SERVER._player_uuids.clear()
        SERVER.mc_version = ""
        SERVER.stop_requested = False
        SERVER.procs, SERVER.stats = {}, {}
        SERVER.tps = SERVER.mspt = None
        SERVER._metric_history = None
        SERVER._last_history_sample = 0
        SERVER.log.clear()
        SERVER.seq = 0
        SERVER.crashes.clear()


@route("GET", "/api/servers")
def server_profiles_get(h, q, b):
    require_owner(h, "manage server profiles")
    config = load_cfg()
    store = server_profiles_load()
    active = config["active_server_profile"]
    profile = next((item for item in store["profiles"] if item["id"] == active), None)
    if profile:
        profile["config"] = server_profile_config(config)
        store["active"] = active
        server_profiles_save(store)
    return {"active": active, "items": [server_profile_view(item, active) for item in store["profiles"]]}


@route("POST", "/api/servers")
def server_profiles_post(h, q, b):
    require_owner(h, "manage server profiles")
    action = b.get("action", "create")
    with _profile_lock:
        config = load_cfg()
        store = server_profiles_load()
        if action == "switch":
            ident = str(b.get("id", ""))
            target = next((item for item in store["profiles"] if item["id"] == ident), None)
            if not target:
                raise ApiError("Server profile not found", 404)
            if ident == config["active_server_profile"]:
                return {"ok": True, "active": ident}
            with SERVER.lock, _cfg_lock:
                config = load_cfg()
                with _jobs_lock:
                    running_jobs = [job for job in JOBS.values()
                                    if job.get("state") == "running" or job.get("finalizing")]
                if (SERVER.running() or SERVER.restart_active or SERVER._process_lock_handle is not None or
                        SERVER.op.locked() or BACKUP_LOCK.locked() or _AUTO_UPDATE_LOCK.locked() or running_jobs):
                    raise ApiError("Stop the server and wait for background tasks to finish before switching profiles.", 409)
                previous = copy.deepcopy(store)
                current = next((item for item in store["profiles"]
                                if item["id"] == config["active_server_profile"]), None)
                if current:
                    current["config"] = server_profile_config(config)
                store["active"] = ident
                server_profiles_save(store)
                updated = copy.deepcopy(config)
                updated.update(validate_server_profile_config(target["config"]))
                updated["active_server_profile"] = ident
                try:
                    save_cfg(updated)
                except Exception:
                    server_profiles_save(previous)
                    raise
            configure_server_profile_storage(ident)
            reset_server_for_profile()
            SERVER.load_tail()
            SERVER.add(f"[panel] Switched to server profile: {target['name']}")
            record_audit("server_profile_switch", f"Switched to server profile {target['name']}",
                         actor=getattr(h, "user_name", "owner"), ip=h.client_address[0])
            return {"ok": True, "active": ident}

        if action in ("create", "import"):
            name = str(b.get("name", "")).strip()
            if not re.fullmatch(r"[\w .-]{1,48}", name):
                raise ApiError("Profile names must be 1-48 letters, numbers, spaces, dots or hyphens")
            if len(store["profiles"]) >= 32:
                raise ApiError("The limit of 32 server profiles has been reached", 409)
            if any(item["name"].casefold() == name.casefold() for item in store["profiles"]):
                raise ApiError("A server profile with that name already exists", 409)
            ident = uuid.uuid4().hex[:12]
            profile_config = server_profile_config(config)
            if action == "import":
                imported = b.get("config")
                if not isinstance(imported, dict) or "server_dir" in imported:
                    raise ApiError("Import a server profile export without a server folder path")
                if set(imported) - (set(SERVER_PROFILE_KEYS) - {"server_dir"}):
                    raise ApiError("The import contains unsupported server settings")
                profile_config.update(imported)
            profile_config["server_dir"] = os.path.join(BASE, "servers", ident)
            profile_config = validate_server_profile_config(profile_config)
            os.makedirs(profile_config["server_dir"], exist_ok=True)
            store["profiles"].append({"id": ident, "name": name, "config": profile_config})
            server_profiles_save(store)
            return {"ok": True, "id": ident}

        if action == "delete":
            ident = str(b.get("id", ""))
            if ident in ("default", config["active_server_profile"]):
                raise ApiError("The default or active server profile cannot be deleted", 409)
            profiles = [item for item in store["profiles"] if item["id"] != ident]
            if len(profiles) == len(store["profiles"]):
                raise ApiError("Server profile not found", 404)
            store["profiles"] = profiles
            server_profiles_save(store)
            return {"ok": True}
    raise ApiError("Choose create, import, switch or delete")


@route("GET", "/api/servers/export")
def server_profile_export(h, q, b):
    require_owner(h, "export server profiles")
    config = load_cfg()
    store = server_profiles_load()
    profile = next((item for item in store["profiles"]
                    if item["id"] == config["active_server_profile"]), None)
    if not profile:
        raise ApiError("The active server profile was not found", 500)
    payload = {"version": 1, "name": profile["name"],
               "config": {key: value for key, value in server_profile_config(config).items()
                          if key != "server_dir"}}
    raw = json.dumps(payload, indent=2).encode("utf-8")
    import io
    send_stream(h, io.BytesIO(raw), len(raw), "server-profile.json")


@route("GET", "/api/public-status", open=True)
def public_server_status(h, q, b):
    config = load_cfg()
    if not config.get("public_status_enabled"):
        raise ApiError("The public server status page is disabled", 404)
    info = SERVER.info()
    return {
        "name": config["public_status_title"],
        "state": info["state"], "players_online": len(info["players"]),
        "max_players": info["max_players"], "version": info.get("mc_version", ""),
        "uptime": info.get("uptime", 0), "maintenance": bool(info.get("maintenance_mode")),
        "updated": int(time.time()),
    }


@route("GET", "/api/diagnostics")
def panel_diagnostics(h, q, b):
    require_owner(h, "view panel diagnostics")
    config = load_cfg()
    directory = server_dir()
    queue = []
    job_history = []
    problems = []
    try:
        queue = queue_load()
    except ApiError as e:
        problems.append(str(e))
    try:
        job_history = job_store_load()
    except ApiError as e:
        problems.append(str(e))
    checks = [
        {"name": "Server folder", "ok": os.path.isdir(directory), "detail": directory},
        {"name": "Server jar", "ok": os.path.isfile(os.path.join(directory, config["jar"])),
         "detail": config["jar"]},
        {"name": "Minecraft EULA", "ok": eula_ok(), "detail": "Accepted" if eula_ok() else "Not accepted"},
        {"name": "Server process", "ok": SERVER.running(), "detail": SERVER.state},
        {"name": "Update queue", "ok": not problems, "detail": f"{len(queue)} queued update(s)"},
        {"name": "Backup storage", "ok": os.path.isdir(BACKUP_DIR) or os.access(os.path.dirname(BACKUP_DIR), os.W_OK),
         "detail": BACKUP_DIR},
        {"name": "Background task history", "ok": not any(item.get("state") == "running" for item in job_history),
         "detail": f"{sum(item.get('state') == 'running' for item in job_history)} task(s) marked running"},
    ]
    try:
        transaction = load_startup_transaction()
        checks.append({"name": "Plugin update recovery", "ok": not transaction["ids"],
                       "detail": f"{len(transaction['ids'])} pending rollback(s)"})
    except ApiError as e:
        checks.append({"name": "Plugin update recovery", "ok": False, "detail": str(e)})
    try:
        if config.get("https_enabled"):
            panel_tls_context(config)
        checks.append({"name": "HTTPS configuration", "ok": True,
                       "detail": "TLS enabled" if config.get("https_enabled") else "TLS disabled"})
    except ApiError as e:
        checks.append({"name": "HTTPS configuration", "ok": False, "detail": str(e)})
    recent_errors = [line for _, line in SERVER.lines_since(0)
                     if re.search(r"\b(error|exception|crash|failed|severe)\b", line, re.I)][-25:]
    try:
        recent_incidents = list(reversed(incident_timeline_load()[-30:]))
        crash_correlation = correlate_server_crashes()
        recovery_suggestions = incident_recovery_suggestions()
        checks.append({"name": "Incident timeline", "ok": True,
                       "detail": f"{len(recent_incidents)} recent incident(s)"})
    except ApiError as e:
        problems.append(str(e))
        recent_incidents = []
        crash_correlation = {"window_seconds": 600, "count": 0, "same_signature_count": 0,
                             "error_signature": "", "repeated": False, "last_crash": None}
        recovery_suggestions = []
        checks.append({"name": "Incident timeline", "ok": False, "detail": str(e)})
    suggestions = list(problems) + recovery_suggestions
    if not checks[0]["ok"]:
        suggestions.append("Create or select a valid server directory.")
    if not checks[1]["ok"]:
        suggestions.append("Install server software or choose the correct jar in Settings.")
    if not checks[2]["ok"]:
        suggestions.append("Review and accept the Minecraft EULA before starting the server.")
    if not checks[8]["ok"]:
        suggestions.append("Correct the HTTPS certificate and key paths, or disable HTTPS.")
    if not checks[7]["ok"]:
        suggestions.append("Review the pending plugin update rollback before starting the server.")
    with _jobs_lock:
        active_jobs = [{"id": job["id"], "title": job["title"], "started": job["started"]}
                       for job in JOBS.values() if job.get("state") == "running"]
    return {"checks": checks, "suggestions": suggestions, "recent_errors": recent_errors,
            "active_jobs": active_jobs, "startup_diagnostic": SERVER.startup_diagnostic,
            "recent_crashes": len(SERVER.crashes), "queued_updates": len(queue),
            "incidents": recent_incidents, "crash_correlation": crash_correlation}


# ---- settings
def public_cfg():
    c = load_cfg()
    c.pop("pw_hash", None)
    c.pop("pw_salt", None)
    for key in ("totp_secret", "totp_pending_secret", "recovery_codes"):
        c.pop(key, None)
    for k in ("users", "api_tokens", "discord_webhook", "discord_token", "discord_changelog_webhook"):
        c.pop(k, None)
    c["command"] = " ".join(build_cmd(c))
    c["server_dir_abs"] = server_dir()
    c["credential_encryption"] = "Windows DPAPI" if os.name == "nt" else "Unavailable on this operating system"
    return c


@route("GET", "/api/settings")
def r_settings(h, q, b):
    return public_cfg()


@route("POST", "/api/settings")
def r_settings_save(h, q, b):
    c = load_cfg()
    old_net = (c["host"], c["port"])
    old_tls = (c.get("https_enabled"), c.get("https_certfile"), c.get("https_keyfile"))
    old_server_dir = c["server_dir"]
    old_maintenance = bool(c.get("maintenance_mode"))
    for k, v in b.items():
        if k in ("xms", "xmx"):
            if not re.fullmatch(r"\d+[MmGg]", str(v)):
                raise ApiError("Memory must look like 2G or 2048M")
        elif k in ("jar", "java_path", "jvm_args", "server_args", "host"):
            v = str(v).strip()
            if k == "jar" and (not v or ".." in v or os.path.isabs(v)):
                raise ApiError("Jar file must be a path inside the server folder")
            if k in ("jvm_args", "server_args"):
                v = re.sub(r"\s*\n\s*", " ", v)
        elif k == "server_dir":
            v = str(v).strip()
            if not v:
                raise ApiError("Server folder cannot be empty")
            if SERVER.running() and v != c["server_dir"]:
                raise ApiError("Stop the server before changing its folder", 409)
        elif k in ("port", "backup_keep", "backup_compression_level", "stop_timeout", "plugin_update_interval",
                   "session_timeout_minutes"):
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ApiError(f"Invalid value for {k}")
            limits = {"port": (1, 65535), "backup_keep": (1, 9999), "backup_compression_level": (0, 9),
                      "stop_timeout": (10, 9999), "plugin_update_interval": (15, 1440),
                      "session_timeout_minutes": (5, 1440)}
            lo, hi = limits.get(k, (1, 9999))
            if not (lo <= v <= hi):
                raise ApiError(f"Invalid value for {k}")
        elif k in ("auto_start", "restart_on_crash", "restart_warn", "backup_enabled", "backup_before_restart", "queue_mode",
                   "backup_compression", "plugin_auto_check", "plugin_auto_queue", "plugin_backup_before_update",
                   "maintenance_mode"):
            v = bool(v)
        elif k == "public_status_enabled":
            if not isinstance(v, bool):
                raise ApiError("Public status must be enabled or disabled")
        elif k == "public_status_title":
            v = str(v).strip()
            if not v or len(v) > 80:
                raise ApiError("Public status page title must be 1-80 characters")
        elif k == "https_enabled":
            if not isinstance(v, bool):
                raise ApiError("HTTPS must be enabled or disabled")
        elif k in ("https_certfile", "https_keyfile"):
            v = str(v).strip()
            if len(v) > 1024 or "\x00" in v:
                raise ApiError("TLS certificate and key paths must be under 1024 characters")
        elif k == "dashboard_thresholds":
            if not isinstance(v, dict):
                raise ApiError("Dashboard warning thresholds must be an object")
            try:
                thresholds = {
                    "cpu": int(v.get("cpu", c["dashboard_thresholds"]["cpu"])),
                    "tps": float(v.get("tps", c["dashboard_thresholds"]["tps"])),
                    "mspt": float(v.get("mspt", c["dashboard_thresholds"]["mspt"])),
                    "ram": int(v.get("ram", c["dashboard_thresholds"]["ram"])),
                    "disk": int(v.get("disk", c["dashboard_thresholds"]["disk"])),
                }
            except (TypeError, ValueError, OverflowError):
                raise ApiError("Dashboard warning thresholds must be numeric")
            if not 1 <= thresholds["cpu"] <= 100 or not 0 <= thresholds["tps"] <= 20 or not 1 <= thresholds["mspt"] <= 10000 or \
                    not 1 <= thresholds["ram"] <= 100 or not 1 <= thresholds["disk"] <= 99:
                raise ApiError("Use CPU/RAM 1-100%, TPS 0-20, MSPT 1-10000 and disk 1-99%")
            v = thresholds
        elif k == "date_time_format":
            if v not in ("locale", "iso", "us", "eu"):
                raise ApiError("Choose a supported date and time format")
        elif k == "backup_type":
            if v not in BACKUP_TYPES:
                raise ApiError("Choose full, world-only or configuration-only backups")
        elif k == "maintenance_message":
            v = str(v).strip()
            if not v or len(v) > 200 or "\n" in v or "\r" in v:
                raise ApiError("Maintenance message must be 1–200 characters on one line")
        elif k == "startup_profiles":
            fields = ("java_path", "jar", "xms", "xmx", "jvm_args", "server_args")
            if not isinstance(v, list) or len(v) > 30:
                raise ApiError("Save up to 30 startup profiles")
            clean = []
            names = set()
            for profile in v:
                if not isinstance(profile, dict):
                    raise ApiError("Invalid startup profile")
                name = str(profile.get("name", "")).strip()
                if not re.fullmatch(r"[\w .-]{1,48}", name) or name.casefold() in names:
                    raise ApiError("Startup profile names must be unique and 1–48 letters, numbers, spaces, dots or hyphens")
                names.add(name.casefold())
                item = {"name": name}
                for field in fields:
                    value = str(profile.get(field, "")).strip()
                    if (not value and not field.endswith("_args")) or len(value) > (2000 if field.endswith("_args") else 512):
                        raise ApiError(f"Invalid {field} in startup profile")
                    if field in ("xms", "xmx") and not re.fullmatch(r"\d+[MmGg]", value):
                        raise ApiError("Profile memory must look like 2G or 2048M")
                    if field == "jar" and (os.path.isabs(value) or ".." in value):
                        raise ApiError("Profile jar must be inside the server folder")
                    item[field] = value
                clean.append(item)
            v = clean
        elif k == "plugin_update_loader":
            if v not in ("paper", "purpur", "spigot", "bukkit", "folia"):
                raise ApiError("Choose a supported plugin loader")
        elif k == "plugin_update_exclusions":
            if not isinstance(v, list) or not all(isinstance(x, str) and re.fullmatch(r"[\w .\-]{1,128}", x) for x in v):
                raise ApiError("Plugin update exclusions must be valid project IDs or filenames")
            v = sorted(set(v))
        elif k == "backup_time":
            if not valid_hhmm(v):
                raise ApiError("Time must look like 04:30")
        elif k == "restart_times":
            if not isinstance(v, list) or not all(valid_hhmm(t) for t in v):
                raise ApiError("Restart times must look like 05:00")
            v = sorted(set(v))
        else:
            continue
        c[k] = v
    if c.get("https_enabled"):
        if not c.get("https_certfile") or not c.get("https_keyfile"):
            raise ApiError("Provide both a TLS certificate and private key before enabling HTTPS")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        try:
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(c["https_certfile"], c["https_keyfile"])
        except (OSError, ssl.SSLError) as e:
            raise ApiError(f"Could not load the HTTPS certificate and key: {e}")
    save_cfg(c)
    sync_active_server_profile(c)
    if c["server_dir"] != old_server_dir:
        SERVER._metric_history = None
        SERVER._last_history_sample = 0
    if old_maintenance != bool(c.get("maintenance_mode")) and SERVER.running():
        message = c["maintenance_message"] if c["maintenance_mode"] else "Maintenance mode is over."
        try:
            SERVER.send("say [Maintenance] " + message)
        except ApiError as e:
            SERVER.add(f"[panel] Could not announce maintenance mode: {e}")
    out = public_cfg()
    out["panel_restart_needed"] = (c["host"], c["port"]) != old_net or (
        c.get("https_enabled"), c.get("https_certfile"), c.get("https_keyfile")) != old_tls
    return out


_r_settings_save_unlocked = r_settings_save


@route("POST", "/api/settings")
def r_settings_save(h, q, b):
    with _profile_lock, SERVER.lock, _cfg_lock:
        return _r_settings_save_unlocked(h, q, b)


@route("GET", "/api/java")
def r_java(h, q, b):
    j = load_cfg()["java_path"] or "java"
    candidates = []
    configured = shutil.which(j) or (j if os.path.isfile(j) else "")
    paths = [configured]
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        paths.append(os.path.join(java_home, "bin", "java.exe" if os.name == "nt" else "java"))
    paths.extend(os.path.join(root, "java.exe" if os.name == "nt" else "java")
                 for root in os.environ.get("PATH", "").split(os.pathsep) if root)
    if os.name == "nt":
        for root in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
            if root:
                paths.extend(glob.glob(os.path.join(root, "Eclipse Adoptium", "*", "bin", "java.exe")))
                paths.extend(glob.glob(os.path.join(root, "Java", "*", "bin", "java.exe")))
                paths.extend(glob.glob(os.path.join(root, "Microsoft", "jdk-*", "bin", "java.exe")))
                paths.extend(glob.glob(os.path.join(root, "Amazon Corretto", "*", "bin", "java.exe")))
    else:
        paths.extend(glob.glob("/usr/lib/jvm/*/bin/java"))
    seen = set()
    for path in paths:
        if path and os.path.isfile(path):
            normalized = os.path.normcase(os.path.realpath(path))
            if normalized not in seen:
                seen.add(normalized)
                candidates.append(path)
    try:
        r = subprocess.run([j, "-version"], capture_output=True, text=True, timeout=15,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return {"ok": r.returncode == 0, "text": (r.stderr or r.stdout).strip(), "candidates": candidates}
    except FileNotFoundError:
        return {"ok": False, "text": f"Java was not found ('{j}'). Install Java 21 or newer, or set its full path.", "candidates": candidates}
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": "Java did not answer in time", "candidates": candidates}


@route("GET", "/api/jar/versions")
def r_jar_versions(h, q, b):
    return {"versions": jar_versions(q.get("type", "paper"))}


@route("POST", "/api/jar/install")
def r_jar_install(h, q, b):
    t, ver = str(b.get("type", "")), str(b.get("version", ""))
    if not ver:
        raise ApiError("Choose a version first")
    if SERVER.running():
        raise ApiError("Stop the server before installing new server software", 409)
    run_job(f"Install {t} {ver}", lambda j: jar_install(t, ver, j))
    return {"ok": True}


# ---- properties
@route("GET", "/api/properties")
def r_props(h, q, b):
    p = read_props()
    if p is None:
        return {"exists": False, "props": []}
    return {"exists": True, "props": p}


@route("POST", "/api/properties")
def r_props_save(h, q, b):
    ch = b.get("changes") or {}
    for k, v in ch.items():
        if not re.fullmatch(r"[\w.\-]+", k) or "\n" in str(v) or "\r" in str(v):
            raise ApiError(f"Invalid property '{k}'")
    if read_props() is None:
        raise ApiError("server.properties does not exist yet. Start the server once to create it.")
    write_props({k: str(v) for k, v in ch.items()})
    return {"ok": True}


# ---- files
@route("GET", "/api/files/list")
def f_list(h, q, b):
    p = safe_path(q.get("path", ""))
    if not os.path.isdir(p):
        raise ApiError("Folder not found", 404)
    items = []
    with os.scandir(p) as it:
        for e in it:
            if not rel_of(p) and e.name == ".cherry-server.lock":
                continue
            try:
                st = e.stat(follow_symlinks=False)
                d = e.is_dir(follow_symlinks=False)
                items.append({"name": e.name, "dir": d, "size": 0 if d else st.st_size,
                              "mtime": int(st.st_mtime), "is_link": e.is_symlink()})
            except OSError:
                pass
    items.sort(key=lambda i: (not i["dir"], i["name"].lower()))
    return {"path": rel_of(p), "items": items}


FILE_HISTORY_LIMIT = 50
FILE_HISTORY_PATH_LIMIT = 200
_file_history_lock = threading.RLock()


def file_history_state():
    path = os.path.join(queue_root(), "file-history.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"files": {}, "updated": {}}
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read file history: {e}", 500)
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict) or not isinstance(data.get("updated"), dict):
        raise ApiError("File history has an invalid format", 500)
    return data


def file_history_save(data):
    os.makedirs(queue_root(), exist_ok=True)
    path = os.path.join(queue_root(), "file-history.json")
    atomic_write_json(path, data)


def file_history_snapshot(path):
    with _file_history_lock:
        if not os.path.isfile(path):
            return None
        size = os.path.getsize(path)
        if size > 2 * 1024 * 1024:
            return None
        with open(path, "rb") as f:
            contents = f.read()
        relative = rel_of(path)
        now, snapshot_id = int(time.time()), uuid.uuid4().hex[:12]
        snapshot_dir = os.path.join(queue_root(), "file-history")
        os.makedirs(snapshot_dir, exist_ok=True)
        snapshot_path = os.path.join(snapshot_dir, snapshot_id + ".bin")
        with open(snapshot_path + ".tmp", "wb") as f:
            f.write(contents)
        os.replace(snapshot_path + ".tmp", snapshot_path)
        data = file_history_state()
        removed = []
        entries = data["files"].setdefault(relative, [])
        entries.insert(0, {"id": snapshot_id, "created": now, "size": size})
        removed.extend(entries[FILE_HISTORY_LIMIT:])
        data["files"][relative] = entries[:FILE_HISTORY_LIMIT]
        data["updated"][relative] = now
        while len(data["files"]) > FILE_HISTORY_PATH_LIMIT:
            oldest = min(data["updated"], key=data["updated"].get)
            removed.extend(data["files"].pop(oldest, []))
            data["updated"].pop(oldest, None)
        file_history_save(data)
        for entry in removed:
            old_id = str(entry.get("id", ""))
            if re.fullmatch(r"[a-f0-9]{12}", old_id):
                try:
                    os.remove(os.path.join(snapshot_dir, old_id + ".bin"))
                except FileNotFoundError:
                    pass
    return snapshot_id


def validate_properties_content(content):
    if "\x00" in content:
        raise ApiError("Properties files cannot contain NUL characters")
    for line_no, line in enumerate(content.splitlines(), 1):
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("#", "!")):
            continue
        key = re.split(r"[=: \t\f]", stripped, maxsplit=1)[0]
        if not key:
            raise ApiError(f"Invalid properties entry on line {line_no}")


def decode_text_file(data):
    if b"\x00" in data:
        raise ApiError("This looks like a binary file and cannot be compared as text", 415)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


@route("GET", "/api/files/search")
def f_search(h, q, b):
    query = str(q.get("q", "")).strip()
    if not query or len(query) > 200:
        raise ApiError("Enter a search term of 1-200 characters")
    root = safe_path(q.get("path", ""))
    if not os.path.isdir(root):
        raise ApiError("Folder not found", 404)
    wanted, items, scanned = query.casefold(), [], 0
    truncated = False
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(directory, name))]
        for name in dirs + files:
            if os.path.normcase(directory) == os.path.normcase(server_dir()) and name == ".cherry-server.lock":
                continue
            scanned += 1
            full = os.path.join(directory, name)
            relative = rel_of(full)
            if wanted in relative.casefold():
                if len(items) >= 500:
                    truncated = True
                    break
                try:
                    info = os.stat(full, follow_symlinks=False)
                    is_dir = os.path.isdir(full) and not os.path.islink(full)
                    items.append({"name": name, "path": relative, "dir": is_dir,
                                  "size": 0 if is_dir else info.st_size, "mtime": int(info.st_mtime)})
                except OSError:
                    continue
            if scanned >= 50000:
                truncated = True
                break
        if truncated:
            break
    items.sort(key=lambda item: (not item["dir"], item["path"].casefold()))
    return {"query": query, "path": rel_of(root), "items": items, "more": truncated}


@route("GET", "/api/files/history")
def f_history(h, q, b):
    path = safe_path(q.get("path", ""))
    relative = rel_of(path)
    with _file_history_lock:
        data = file_history_state()
    items = data["files"].get(relative, [])
    if not os.path.isfile(path) and not items:
        raise ApiError("File not found", 404)
    return {"path": relative, "items": items}


@route("GET", "/api/files/compare")
def f_compare(h, q, b):
    path = safe_path(q.get("path", ""))
    snapshot_id = str(q.get("id", ""))
    if not re.fullmatch(r"[a-f0-9]{12}", snapshot_id):
        raise ApiError("Invalid history snapshot ID")
    relative = rel_of(path)
    with _file_history_lock:
        data = file_history_state()
        if not any(item.get("id") == snapshot_id for item in data["files"].get(relative, [])):
            raise ApiError("File history snapshot not found", 404)
    snapshot = os.path.join(queue_root(), "file-history", snapshot_id + ".bin")
    if not os.path.isfile(snapshot) or not os.path.isfile(path):
        raise ApiError("The current file or history snapshot is missing", 404)
    if os.path.getsize(snapshot) > 2 * 1024 * 1024 or os.path.getsize(path) > 2 * 1024 * 1024:
        raise ApiError("Files larger than 2 MB cannot be compared", 413)
    with open(snapshot, "rb") as f:
        before = decode_text_file(f.read())
    with open(path, "rb") as f:
        current = decode_text_file(f.read())
    return {"path": relative, "before": before, "current": current}


@route("POST", "/api/files/validate")
def f_validate(h, q, b):
    path = safe_path(b.get("path", ""))
    content = b.get("content")
    if not isinstance(content, str):
        raise ApiError("File content must be text")
    ext = os.path.splitext(path)[1].lower()
    if ext in (".json", ".yml", ".yaml"):
        validate_plugin_config(path, content)
    elif ext == ".properties":
        if len(content.encode("utf-8")) > 2 * 1024 * 1024:
            raise ApiError("Configuration files must be 2 MB or smaller", 413)
        validate_properties_content(content)
    else:
        raise ApiError("Only JSON, YAML and Properties files can be validated")
    return {"ok": True}


@route("GET", "/api/files/read")
def f_read(h, q, b):
    p = safe_path(q.get("path", ""))
    if not os.path.isfile(p):
        raise ApiError("File not found", 404)
    initial = os.stat(p)
    if initial.st_size > 2 * 1024 * 1024:
        raise ApiError("This file is larger than 2 MB. Download it instead.", 413)
    with open(p, "rb") as f:
        data = f.read()
    current = os.stat(p)
    if (initial.st_mtime_ns, initial.st_size) != (current.st_mtime_ns, current.st_size):
        raise ApiError("This file changed while it was being opened. Reopen it before editing.", 409)
    text = decode_text_file(data)
    enc = "utf-8" if _is_utf8(data) else "latin-1"
    crlf = "\r\n" in text
    return {"content": text.replace("\r\n", "\n"), "encoding": enc, "crlf": crlf,
            "size": len(data), "mtime": str(current.st_mtime_ns)}


def _is_utf8(data):
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


@route("POST", "/api/files/write")
def f_write(h, q, b):
    p = safe_path(b.get("path", ""))
    if not os.path.isfile(p):
        raise ApiError("File not found", 404)
    text = b.get("content")
    if not isinstance(text, str):
        raise ApiError("File content must be text")
    if len(text.encode("utf-8")) > 2 * 1024 * 1024:
        raise ApiError("Edited files must be 2 MB or smaller", 413)
    if "\x00" in text:
        raise ApiError("Text files cannot contain NUL characters")
    ext = os.path.splitext(p)[1].lower()
    if ext in (".json", ".yml", ".yaml"):
        validate_plugin_config(p, text)
    elif ext == ".properties":
        validate_properties_content(text)
    text = text.replace("\r\n", "\n")
    if b.get("crlf"):
        text = text.replace("\n", "\r\n")
    enc = b.get("encoding") if b.get("encoding") in ("utf-8", "latin-1") else "utf-8"
    try:
        contents = text.encode(enc)
    except UnicodeEncodeError as e:
        raise ApiError(f"Text cannot be saved using the original {enc} encoding: {e}")
    tmp = p + "." + uuid.uuid4().hex + ".tmp"
    with _file_history_lock:
        mtime_ns = b.get("mtime")
        if mtime_ns is not None and str(os.stat(p).st_mtime_ns) != str(mtime_ns):
            raise ApiError("This file changed since it was opened. Reopen it before saving.", 409)
        if os.path.getsize(p) > 2 * 1024 * 1024:
            raise ApiError("Files larger than 2 MB cannot be edited or backed up here.", 413)
        history_id = file_history_snapshot(p)
        try:
            with open(tmp, "wb") as f:
                f.write(contents)
            os.replace(tmp, p)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    return {"ok": True, "history_id": history_id, "mtime": str(os.stat(p).st_mtime_ns)}


@route("POST", "/api/files/mkdir")
def f_mkdir(h, q, b):
    p = os.path.join(safe_path(b.get("path", "")), valid_name(b.get("name")))
    safe_path(rel_of(os.path.dirname(p)) + "/" + os.path.basename(p))
    if os.path.exists(p):
        raise ApiError("Something with that name already exists", 409)
    os.makedirs(p)
    return {"ok": True}


@route("POST", "/api/files/newfile")
def f_newfile(h, q, b):
    p = os.path.join(safe_path(b.get("path", "")), valid_name(b.get("name")))
    if os.path.exists(p):
        raise ApiError("Something with that name already exists", 409)
    open(p, "wb").close()
    return {"ok": True}


@route("POST", "/api/files/delete")
def f_delete(h, q, b):
    errs = 0
    first_error = ""
    paths = b.get("paths", [])
    if not isinstance(paths, list):
        raise ApiError("Choose files or folders to delete")
    for rel in paths:
        p = safe_path(rel)
        if os.path.normcase(p) == os.path.normcase(os.path.realpath(server_dir())):
            raise ApiError("You can't delete the server folder itself")
        try:
            if os.path.isfile(p) and not os.path.islink(p):
                file_history_snapshot(p)
            remove_path(p)
        except (OSError, ApiError) as e:
            errs += 1
            first_error = first_error or f"{rel}: {getattr(e, 'strerror', None) or e}"
            SERVER.add(f"[panel] Could not delete {rel}: {e}")
    if errs:
        raise ApiError(f"{errs} item(s) could not be deleted ({first_error}). "
                       "Files in use by the running server can't be removed until it stops.")
    return {"ok": True}


@route("POST", "/api/files/rename")
def f_rename(h, q, b):
    p = safe_path(b.get("path", ""))
    dst = os.path.join(os.path.dirname(p), valid_name(b.get("name")))
    if os.path.exists(dst):
        raise ApiError("Something with that name already exists", 409)
    if os.path.isfile(p) and not os.path.islink(p):
        file_history_snapshot(p)
    os.rename(p, dst)
    return {"ok": True}


@route("POST", "/api/files/transfer")
def f_transfer(h, q, b):
    dest = safe_path(b.get("dest", ""))
    os.makedirs(dest, exist_ok=True)
    op = b.get("op")
    if op not in ("copy", "move"):
        raise ApiError("Choose copy or move")
    paths = b.get("paths", [])
    if not isinstance(paths, list) or not paths:
        raise ApiError("Choose files or folders to transfer")
    copy = op == "copy"
    for rel in paths:
        p = safe_path(rel)
        t = os.path.join(dest, os.path.basename(p))
        if os.path.exists(t):
            raise ApiError(f"'{os.path.basename(p)}' already exists in the destination", 409)
        if os.path.isdir(p) and os.path.normcase(dest + os.sep).startswith(os.path.normcase(p + os.sep)):
            raise ApiError("You can't put a folder inside itself")
        if copy:
            shutil.copytree(p, t) if os.path.isdir(p) else shutil.copy2(p, t)
        else:
            shutil.move(p, t)
    return {"ok": True}


@route("POST", "/api/files/zip")
def f_zip(h, q, b):
    selected = b.get("paths", [])
    if not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        raise ApiError("Nothing selected")
    paths = list(dict.fromkeys(safe_path(x) for x in selected))
    parent = os.path.commonpath(paths)
    if not os.path.isdir(parent):
        parent = os.path.dirname(parent)
    if parent in paths and os.path.isdir(parent):
        parent = os.path.dirname(parent)
    name = valid_name(b.get("name") or "archive.zip")
    name = name if name.lower().endswith(".zip") else name + ".zip"
    target = os.path.join(parent, name)
    if os.path.exists(target):
        raise ApiError("A file with that name already exists", 409)
    if any(os.path.isdir(path) and os.path.commonpath((path, target)) == path for path in paths):
        raise ApiError("The archive cannot be created inside a selected folder")

    def work(job):
        files = []
        for p in paths:
            files += [fp for fp in iter_files(p) if not os.path.islink(fp)] if os.path.isdir(p) else [p]
        if not files:
            raise ApiError("The selected items contain no files")
        temp = target + "." + uuid.uuid4().hex + ".part"
        try:
            with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as zf:
                for i, fp in enumerate(files):
                    archive_name = os.path.relpath(fp, parent).replace("\\", "/")
                    if archive_name.startswith("../") or archive_name == "..":
                        raise ApiError("A selected file is outside the archive folder")
                    zf.write(fp, archive_name)
                    job["progress"] = (i + 1) / max(len(files), 1)
            os.replace(temp, target)
        finally:
            if os.path.exists(temp):
                os.remove(temp)
        return f"Created {name}"
    run_job(f"Zip {name}", work)
    return {"ok": True}


@route("POST", "/api/files/unzip")
def f_unzip(h, q, b):
    p = safe_path(b.get("path", ""))
    if not zipfile.is_zipfile(p):
        raise ApiError("That is not a zip file")
    overwrite = b.get("overwrite", False)
    if not isinstance(overwrite, bool):
        raise ApiError("Choose whether existing files should be replaced")
    conflicts = []
    dest = os.path.dirname(p)
    with zipfile.ZipFile(p, "r") as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            member = info.filename.replace("\\", "/")
            target = os.path.realpath(os.path.join(dest, *member.split("/")))
            if not is_within_path(dest, target):
                raise ApiError("The zip contains unsafe paths", 403)
            if os.path.exists(target):
                conflicts.append(member)
    if conflicts and not overwrite:
        return {"confirm_overwrite": True, "conflicts": conflicts[:50], "more": len(conflicts) > 50}
    run_job(f"Extract {os.path.basename(p)}", lambda j: (safe_extract(p, os.path.dirname(p), j), "Extracted")[1])
    return {"ok": True}


@route("GET", "/api/files/download")
def f_download(h, q, b):
    p = safe_path(q.get("path", ""))
    if os.path.isdir(p):
        tmp = tempfile.TemporaryFile()
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for fp in iter_files(p):
                try:
                    zf.write(fp, os.path.relpath(fp, os.path.dirname(p)))
                except OSError:
                    pass
        size = tmp.tell()
        tmp.seek(0)
        send_stream(h, tmp, size, (os.path.basename(p) or "server") + ".zip")
    elif os.path.isfile(p):
        send_stream(h, open(p, "rb"), os.path.getsize(p), os.path.basename(p))
    else:
        raise ApiError("Not found", 404)


@route("GET", "/api/files/download-zip")
def f_download_zip(h, q, b):
    try:
        selected = json.loads(q.get("paths", ""))
    except ValueError:
        raise ApiError("Invalid selected file list")
    if not isinstance(selected, list) or not 1 <= len(selected) <= 100 or not all(isinstance(p, str) for p in selected):
        raise ApiError("Choose between 1 and 100 files or folders")
    paths = list(dict.fromkeys(safe_path(p) for p in selected))
    if len(paths) == 1 and os.path.isdir(paths[0]):
        base = os.path.dirname(paths[0])
    else:
        base = os.path.commonpath(paths)
        if not os.path.isdir(base):
            base = os.path.dirname(base)
        elif base in paths:
            base = os.path.dirname(base)
    tmp = tempfile.TemporaryFile()
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
            seen = set()
            files = []
            for path in paths:
                files.extend(fp for fp in iter_files(path) if not os.path.islink(fp)) if os.path.isdir(path) else files.append(path)
            for path in files:
                if os.path.islink(path):
                    continue
                member = os.path.relpath(path, base).replace("\\", "/")
                if member.startswith("../") or member == "..":
                    raise ApiError("A selected file is outside the download folder")
                if member not in seen:
                    archive.write(path, member)
                    seen.add(member)
        size = tmp.tell()
        tmp.seek(0)
        send_stream(h, tmp, size, "selected-files.zip")
    except Exception:
        tmp.close()
        raise


@route("POST", "/api/files/upload", raw=True)
def f_upload(h, q, b):
    try:
        name = q.get("name", "").replace("\\", "/").strip("/")
        if not name or any(part in ("", ".", "..") for part in name.split("/")):
            raise ApiError("Bad file name")
        target = safe_path((q.get("path", "").strip("/") + "/" + name))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.isdir(target):
            raise ApiError("A folder with that name exists")
        if os.path.exists(target) and q.get("overwrite") != "1":
            raise ApiError("A file with that name already exists", 409)
    except (ApiError, OSError):
        drain(h)
        raise
    tmp = target + ".uploading"
    try:
        receive(h, tmp)
        if os.path.isfile(target) and not os.access(target, os.W_OK):
            _make_writable(target)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return {"ok": True}


def receive(h, tmp):
    n = int(h.headers.get("Content-Length") or 0)
    with open(tmp, "wb") as f:
        left = n
        while left > 0:
            chunk = h.rfile.read(min(1 << 20, left))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    h._body_read = True
    if left > 0:
        os.remove(tmp)
        raise ApiError("Upload was interrupted")


# ---- queued updates and custom jars
@route("POST", "/api/queue/upload", raw=True)
def queue_upload(h, q, b):
    """A jar the user provides. Finds what it replaces; may answer with a question instead of installing."""
    try:
        typ, name = q.get("type", "plugin"), valid_name(q.get("name", ""))
        if typ not in QUEUE_TYPES or not name.lower().endswith(".jar"):
            raise ApiError("Choose a plugin or mod .jar file")
        replace = os.path.basename(q.get("replaces", ""))
        if replace and not os.path.isfile(os.path.join(type_dir(typ), replace)):
            raise ApiError("The file you are replacing no longer exists", 404)
        tmp = temp_jar_path()
    except (ApiError, OSError):
        drain(h)
        raise
    try:
        receive(h, tmp)
        if not zipfile.is_zipfile(tmp):
            raise ApiError(f"{name} is not a valid jar file")
        mode, ident = q.get("mode", ""), jar_id(tmp, typ)
        replaces = [replace] if replace else []
        if replace and q.get("force") != "1":
            other = jar_id(os.path.join(type_dir(typ), replace), typ)
            if ident and other and ident != other:
                return {"ask": "mismatch", "new": ident, "old": other}
        if not mode and SERVER.running() and not load_cfg()["queue_mode"] and old_files(typ, name, ident, replaces):
            return {"ask": "queue"}
        queued = commit_jar(typ, tmp, name, replaces, None, mode)
        return {"ok": True, "queued": queued, "name": name}
    finally:
        discard(tmp)


@route("GET", "/api/queue")
def queue_list(h, q, b):
    return {"items": [{"id": e["id"], "type": e["type"], "name": e["name"], "replaces": e["replaces"],
                       "added": e["added"]} for e in queue_load()]}


@route("POST", "/api/queue/cancel")
def queue_cancel(h, q, b):
    with SERVER.lock:
        items = queue_load()
        for e in items:
            if e["id"] == b.get("id"):
                discard(os.path.join(queue_root(), e["file"]))
        queue_save([e for e in items if e["id"] != b.get("id")])
    return {"ok": True}


# ---- panel updates from GitHub
@route("GET", "/api/update/check")
def update_check(h, q, b):
    try:
        return dict(update.check(), version=VERSION)
    except update.UpdateError as e:
        return {"error_text": str(e), "version": VERSION}


@route("POST", "/api/update/apply")
def update_apply(h, q, b):
    global RESTART_PANEL
    if BACKUP_LOCK.locked() or SERVER.restart_active:
        raise ApiError("Wait for the backup or server restart to finish before updating the panel", 409)
    with SERVER.lock:
        try:
            result = update.apply(server_dir())
        except update.UpdateError as e:
            raise ApiError(str(e), 502)
    if result["changed"]:
        RESTART_PANEL = True
        threading.Timer(1.0, HTTPD.shutdown).start()
    return result


# ---- existing server folders
def host_dirs(path):
    if not path:
        if os.name == "nt":
            import string
            return {"path": "", "parent": None, "home": os.path.expanduser("~"),
                    "dirs": [{"name": d + ":\\", "srv": False} for d in string.ascii_uppercase if os.path.exists(d + ":\\")]}
        path = os.path.expanduser("~")
    p = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(p):
        raise ApiError("That folder doesn't exist", 404)
    dirs = []
    try:
        for e in os.scandir(p):
            try:
                if e.is_dir() and not e.name.startswith("$"):
                    dirs.append({"name": e.name, "srv": os.path.isfile(os.path.join(e.path, "server.properties"))})
            except OSError:
                pass
    except PermissionError:
        raise ApiError("No permission to open that folder", 403)
    parent = os.path.dirname(p)
    if parent == p:
        parent = "" if os.name == "nt" else None
    return {"path": p, "parent": parent, "home": os.path.expanduser("~"), "dirs": sorted(dirs, key=lambda d: d["name"].lower())}


def inspect_server(path):
    p = os.path.abspath(os.path.expanduser(str(path or "").strip().strip('"')))
    if not str(path or "").strip() or not os.path.isdir(p):
        raise ApiError("That folder doesn't exist on this PC", 404)
    try:
        names = os.listdir(p)
    except PermissionError:
        raise ApiError("No permission to read that folder", 403)
    jars = sorted(n for n in names if n.lower().endswith(".jar") and os.path.isfile(os.path.join(p, n)))

    def score(n):
        l = n.lower()
        if "installer" in l:
            return 99
        if l == "server.jar":
            return 0
        return 1 if re.search(r"paper|purpur|folia|spigot|fabric|server|minecraft", l) else 2
    suggested = sorted(jars, key=lambda n: (score(n), n.lower()))[0] if jars else ""
    if suggested and score(suggested) == 99:
        suggested = ""
    props = {}
    try:
        with open(os.path.join(p, "server.properties"), encoding="utf-8", errors="replace") as f:
            for ln in f:
                if "=" in ln and not ln.lstrip().startswith("#"):
                    k, v = ln.rstrip("\r\n").split("=", 1)
                    props[k.strip()] = v.strip()
    except OSError:
        pass
    worlds = [n for n in names if os.path.isfile(os.path.join(p, n, "level.dat"))]
    count = lambda d: len([n for n in os.listdir(os.path.join(p, d)) if n.lower().endswith(".jar")]) if os.path.isdir(os.path.join(p, d)) else 0
    ver = ""
    try:
        with open(os.path.join(p, "version_history.json"), encoding="utf-8") as f:
            m = re.search(r"\(MC: ([^)]+)\)", json.load(f).get("currentVersion", ""))
            ver = m.group(1) if m else ""
    except Exception:
        pass
    if not ver and suggested:
        m = re.search(r"(\d+\.\d+(?:\.\d+)?)", suggested)
        ver = m.group(1) if m else ""
    forge = os.path.isfile(os.path.join(p, "user_jvm_args.txt")) or os.path.isdir(os.path.join(p, "libraries", "net", "minecraftforge")) \
        or os.path.isdir(os.path.join(p, "libraries", "net", "neoforged"))
    eula = False
    try:
        with open(os.path.join(p, "eula.txt"), encoding="utf-8", errors="replace") as f:
            eula = re.search(r"^\s*eula\s*=\s*true", f.read(), re.I | re.M) is not None
    except OSError:
        pass
    return {"path": p, "jars": jars, "suggested": suggested, "has_properties": bool(props), "eula": eula,
            "worlds": worlds[:6], "level_name": props.get("level-name", ""), "plugins": count("plugins"), "mods": count("mods"),
            "version": ver, "forge": forge, "is_current": os.path.normcase(p) == os.path.normcase(os.path.realpath(server_dir())),
            "port": props.get("server-port", "")}


@route("GET", "/api/fs/browse")
def fs_browse(h, q, b):
    return host_dirs(q.get("path", ""))


@route("GET", "/api/server/inspect")
def server_inspect(h, q, b):
    return inspect_server(q.get("path", ""))


@route("POST", "/api/server/use")
def server_use(h, q, b):
    if SERVER.running():
        raise ApiError("Stop the server before switching to another folder", 409)
    info = inspect_server(b.get("path"))
    jar = str(b.get("jar") or info["suggested"] or "")
    if not jar:
        raise ApiError("No .jar file found in that folder. Choose the folder that contains your server jar.")
    if ".." in jar or os.path.isabs(jar) or not os.path.isfile(os.path.join(info["path"], jar)):
        raise ApiError("That jar isn't in the folder")
    c = load_cfg()
    c["server_dir"], c["jar"] = info["path"], jar
    save_cfg(c)
    sync_active_server_profile(c)
    with SERVER.lock:
        SERVER.log.clear()
        SERVER.players.clear()
        SERVER.mc_version = info["version"] or ""
    SERVER.add("[panel] Now using server folder " + info["path"])
    SERVER.load_tail()
    return public_cfg()


_r_server_use_unlocked = server_use


@route("POST", "/api/server/use")
def server_use(h, q, b):
    with _profile_lock, SERVER.lock, _cfg_lock:
        return _r_server_use_unlocked(h, q, b)


# ---- modrinth
@route("GET", "/api/mr/search")
def mr_search(h, q, b):
    loader = q.get("loader", "paper")
    facets = [["categories:" + l for l in LOADERS.get(loader, [loader])]]
    if q.get("version"):
        facets.append(["versions:" + q["version"]])
    if q.get("type") == "mod":
        facets.append(["server_side:required", "server_side:optional"])
    params = {"limit": 20, "offset": int(q.get("offset", 0) or 0), "index": q.get("sort", "relevance"), "facets": json.dumps(facets)}
    if q.get("q"):
        params["query"] = q["q"]
    r = http_json(f"{MR}/search?" + urllib.parse.urlencode(params))
    keys = ("project_id", "slug", "title", "description", "author", "downloads", "icon_url")
    return {"hits": [{k: x.get(k) for k in keys} for x in r.get("hits", [])], "total": r.get("total_hits", 0)}


@route("POST", "/api/mr/install")
def mr_install_route(h, q, b):
    if not re.fullmatch(r"[\w\-]+", str(b.get("project_id", ""))):
        raise ApiError("Bad project")
    type_dir(b.get("type", "plugin"))
    run_job(f"Install {b.get('title') or 'project'}", lambda j: mr_install(b, j))
    return {"ok": True}


@route("GET", "/api/mr/installed")
def mr_installed(h, q, b):
    typ = q.get("type", "plugin")
    items = mr_files(typ)
    if typ == "plugin":
        with _plugin_state_lock:
            state = plugin_state_load()
        with _reg_lock:
            installed_ids = {meta.get("project_id") for meta in reg_load().get("plugin", {}).values()}
        for item in items:
            item["category"] = state["categories"].get(item.get("project_id") or item["name"], "")
            item["ignored_update"] = (item.get("project_id") or item["name"]) in state["ignored_updates"]
            item["missing_dependencies"] = [dep.get("project_id") for dep in item.get("dependencies", [])
                                            if dep.get("dependency_type") == "required" and
                                            dep.get("project_id") not in installed_ids]
    return {"items": items, "dir": rel_of(type_dir(typ))}


@route("GET", "/api/mr/details")
def mr_plugin_details(h, q, b):
    name = os.path.basename(str(q.get("name", "")))
    installed = next((item for item in mr_files("plugin") if item["name"] == name), None)
    if not installed:
        raise ApiError("Plugin not found", 404)
    project = {}
    versions = []
    authors = []
    info_errors = []
    if installed.get("project_id"):
        try:
            project = http_json(f"{MR}/project/{installed['project_id']}")
        except ApiError as e:
            info_errors.append(f"Project metadata unavailable: {e}")
        if project.get("team"):
            try:
                team = http_json(f"{MR}/team/{project['team']}")
                authors = [member.get("user", {}).get("username", "") for member in team if member.get("user")]
            except ApiError as e:
                info_errors.append(f"Plugin authors unavailable: {e}")
        params = {"loaders": json.dumps(LOADERS.get(load_cfg().get("plugin_update_loader", "paper"), ["paper"]))}
        if SERVER.mc_version or detect_version():
            params["game_versions"] = json.dumps([SERVER.mc_version or detect_version()])
        try:
            versions = http_json(f"{MR}/project/{installed['project_id']}/version?" + urllib.parse.urlencode(params))
        except ApiError as e:
            info_errors.append(f"Compatible versions unavailable: {e}")
    dependencies = installed.get("dependencies") or []
    with _reg_lock:
        present = {meta.get("project_id") for meta in reg_load().get("plugin", {}).values()}
    missing = [{"project_id": dep.get("project_id"), "version_id": dep.get("version_id")}
               for dep in dependencies if dep.get("dependency_type") == "required" and
               dep.get("project_id") and dep["project_id"] not in present]
    game_version = SERVER.mc_version or detect_version()
    supported = installed.get("game_versions") or []
    incompatible = bool(game_version and supported and game_version not in supported)
    log_path = os.path.join(server_dir(), "logs", "latest.log")
    errors = []
    try:
        with open(log_path, "rb") as f:
            f.seek(max(0, os.path.getsize(log_path) - 2 * 1024 * 1024))
            lines = f.read().decode("utf-8", "replace").splitlines()
        needle = (installed.get("title") or os.path.splitext(name)[0]).lower()
        errors = [line for line in lines if needle in line.lower() and
                  re.search(r"\b(error|exception|severe|failed|could not|unable to)\b", line, re.I)][-20:]
    except OSError:
        pass
    config_folder = installed.get("title") or os.path.splitext(base_name(name))[0]
    config_path = os.path.join(type_dir("plugin"), config_folder)
    has_config = os.path.isdir(config_path)
    dependencies = [{
        "project_id": dep.get("project_id", ""), "type": dep.get("dependency_type", "optional"),
        "present": dep.get("project_id") in present,
    } for dep in dependencies]
    return {
        "item": installed, "description": project.get("description") or installed.get("description", ""),
        "author": project.get("author") or installed.get("author", ""),
        "authors": authors or ([project["author"]] if project.get("author") else []),
        "source_url": project.get("source_url") or installed.get("source_url", ""),
        "modrinth_url": f"https://modrinth.com/plugin/{project.get('slug') or installed.get('project_id')}" if installed.get("project_id") else "",
        "categories": project.get("categories") or installed.get("categories", []),
        "latest_version": ({"version": versions[0].get("version_number", ""),
                            "game_versions": versions[0].get("game_versions", []),
                            "loaders": versions[0].get("loaders", [])} if versions else None),
        "dependencies": dependencies, "missing_dependencies": missing,
        "compatible": not incompatible, "game_version": game_version, "supported_game_versions": supported,
        "errors": errors, "health": "errors" if errors else "healthy", "info_errors": info_errors,
        "config_folder": config_folder if has_config else "",
    }


@route("POST", "/api/mr/management")
def mr_plugin_management(h, q, b):
    action = str(b.get("action", ""))
    with _plugin_state_lock:
        state = plugin_state_load()
        if action == "ignore-update":
            key = str(b.get("key", ""))
            if not re.fullmatch(r"[\w .\-]{1,128}", key):
                raise ApiError("Invalid plugin identifier")
            ignored = set(state["ignored_updates"])
            ignored.add(key) if b.get("ignored") else ignored.discard(key)
            state["ignored_updates"] = sorted(ignored)
        elif action == "category":
            key, category = str(b.get("key", "")), str(b.get("category", "")).strip()
            if not re.fullmatch(r"[\w .\-]{1,128}", key) or len(category) > 40:
                raise ApiError("Invalid plugin category")
            if category:
                state["categories"][key] = category
            else:
                state["categories"].pop(key, None)
        elif action == "collection-create":
            name = str(b.get("name", "")).strip()
            if not re.fullmatch(r"[\w -]{1,40}", name) or name in state["collections"]:
                raise ApiError("Collection names must be unique and 1-40 characters")
            state["collections"][name] = []
        elif action in ("collection-add", "collection-remove", "collection-delete"):
            collection = str(b.get("collection", ""))
            if collection not in state["collections"]:
                raise ApiError("Plugin collection not found", 404)
            if action == "collection-delete":
                del state["collections"][collection]
            else:
                names = b.get("names", [])
                if not isinstance(names, list) or not all(isinstance(n, str) and re.fullmatch(r"[\w .\-]{1,128}", n) for n in names):
                    raise ApiError("Invalid collection plugin list")
                current = set(state["collections"][collection])
                current.update(names) if action == "collection-add" else current.difference_update(names)
                state["collections"][collection] = sorted(current)
        else:
            raise ApiError("Unknown plugin management action")
        plugin_state_save(state)
    return {"ok": True}


@route("GET", "/api/mr/management")
def mr_plugin_management_get(h, q, b):
    with _plugin_state_lock:
        state = plugin_state_load()
    return {"ignored_updates": state["ignored_updates"], "categories": state["categories"],
            "collections": state["collections"]}


@route("GET", "/api/mr/plugin-history")
def mr_plugin_history(h, q, b):
    with _plugin_state_lock:
        state = plugin_state_load()
    return {"items": state["history"][:100]}


@route("GET", "/api/mr/configs")
def mr_plugin_configs(h, q, b):
    plugin_name = str(q.get("name", ""))
    root = plugin_config_root(plugin_name)
    files = []
    for path in iter_files(root):
        relative = os.path.relpath(path, root).replace("\\", "/")
        if relative.lower().endswith((".yml", ".yaml", ".json")):
            st = os.stat(path)
            files.append({"name": relative, "size": st.st_size, "mtime": int(st.st_mtime)})
    return {"items": sorted(files, key=lambda x: x["name"].lower())}


@route("GET", "/api/mr/config")
def mr_plugin_config_read(h, q, b):
    path = plugin_config_path(q.get("name", ""), q.get("file", ""))
    if not os.path.isfile(path):
        raise ApiError("Configuration file not found", 404)
    if os.path.getsize(path) > 2 * 1024 * 1024:
        raise ApiError("Configuration files must be 2 MB or smaller", 413)
    with open(path, encoding="utf-8-sig") as f:
        content = f.read()
    validate_plugin_config(path, content)
    return {"content": content, "file": q.get("file", "")}


@route("POST", "/api/mr/config-validate")
def mr_plugin_config_validate(h, q, b):
    path = plugin_config_path(b.get("name", ""), b.get("file", ""))
    content = b.get("content")
    if not isinstance(content, str):
        raise ApiError("Configuration content must be text")
    validate_plugin_config(path, content)
    return {"ok": True}


def save_plugin_config_snapshot(state_key, content):
    snapshot_id = uuid.uuid4().hex[:12]
    snapshot_rel = os.path.join("plugin-config-history", snapshot_id + ".txt").replace("\\", "/")
    snapshot_path = os.path.join(queue_root(), snapshot_rel)
    os.makedirs(os.path.dirname(snapshot_path), exist_ok=True)
    with open(snapshot_path + ".tmp", "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(snapshot_path + ".tmp", snapshot_path)
    with _plugin_state_lock:
        state = plugin_state_load()
        history = state["config_history"].setdefault(state_key, [])
        history.insert(0, {"id": snapshot_id, "created": int(time.time()), "path": snapshot_rel})
        removed = history[50:]
        state["config_history"][state_key] = history[:50]
        plugin_state_save(state)
    for item in removed:
        old_id = str(item.get("id", ""))
        if re.fullmatch(r"[a-f0-9]{12}", old_id):
            discard(os.path.join(queue_root(), "plugin-config-history", old_id + ".txt"))
    return snapshot_id


@route("POST", "/api/mr/config")
def mr_plugin_config_write(h, q, b):
    path = plugin_config_path(b.get("name", ""), b.get("file", ""))
    content = b.get("content")
    if not isinstance(content, str):
        raise ApiError("Configuration content must be text")
    validate_plugin_config(path, content)
    if not os.path.isfile(path):
        raise ApiError("Configuration file not found", 404)
    state_key = f"{b.get('name')}/{b.get('file')}"
    with open(path, encoding="utf-8-sig") as f:
        previous = f.read()
    state_key = re.sub(r"[^A-Za-z0-9._/-]", "_", state_key)
    snapshot_id = save_plugin_config_snapshot(state_key, previous)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.replace(tmp, path)
    return {"ok": True, "backup_id": snapshot_id}


@route("GET", "/api/mr/config-history")
def mr_plugin_config_history(h, q, b):
    key = re.sub(r"[^A-Za-z0-9._/-]", "_", f"{q.get('name', '')}/{q.get('file', '')}")
    with _plugin_state_lock:
        history = plugin_state_load()["config_history"].get(key, [])
    return {"items": [{"id": item["id"], "created": item["created"]} for item in history]}


@route("POST", "/api/mr/config-restore")
def mr_plugin_config_restore(h, q, b):
    path = plugin_config_path(b.get("name", ""), b.get("file", ""))
    if not os.path.isfile(path):
        raise ApiError("Configuration file not found", 404)
    key = re.sub(r"[^A-Za-z0-9._/-]", "_", f"{b.get('name', '')}/{b.get('file', '')}")
    with _plugin_state_lock:
        state = plugin_state_load()
        history = state["config_history"].get(key, [])
        snapshot = next((item for item in history if item.get("id") == b.get("id")), None)
    if not snapshot:
        raise ApiError("Configuration history entry not found", 404)
    snapshot_path = os.path.realpath(os.path.join(queue_root(), snapshot.get("path", "")))
    history_root = os.path.realpath(os.path.join(queue_root(), "plugin-config-history"))
    if not is_within_path(history_root, snapshot_path) or not os.path.isfile(snapshot_path):
        raise ApiError("Configuration backup is missing", 404)
    with open(snapshot_path, encoding="utf-8") as f:
        content = f.read()
    validate_plugin_config(path, content)
    with open(path, encoding="utf-8-sig") as f:
        current = f.read()
    save_plugin_config_snapshot(key, current)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.replace(path + ".tmp", path)
    return {"ok": True}


@route("POST", "/api/mr/toggle")
def mr_toggle(h, q, b):
    d = type_dir(b.get("type", "plugin"))
    n = os.path.basename(str(b.get("name", "")))
    p = os.path.join(d, n)
    if not os.path.isfile(p):
        raise ApiError("File not found", 404)
    os.rename(p, os.path.join(d, n[:-9] if n.endswith(".disabled") else n + ".disabled"))
    return {"ok": True}


@route("POST", "/api/mr/remove")
def mr_remove(h, q, b):
    typ = b.get("type", "plugin")
    d = type_dir(typ)
    n = os.path.basename(str(b.get("name", "")))
    p = os.path.join(d, n)
    if not os.path.isfile(p):
        raise ApiError("File not found", 404)
    with _reg_lock:
        old_meta = reg_load().get(typ, {}).get(base_name(n), {})
    os.remove(p)
    with SERVER.lock:  # otherwise a queued update would bring the plugin back
        queue_drop(typ, [n])
    with _reg_lock:
        reg = reg_load()
        reg.get(typ, {}).pop(n[:-9] if n.endswith(".disabled") else n, None)
        reg_save(reg)
    if typ == "plugin":
        title = old_meta.get("title") or os.path.splitext(base_name(n))[0]
        plugin_history_add("remove", title, n, old_meta.get("project_id", ""), old_meta.get("version", ""), "")
        notify("plugin_remove", f"🗑️ Removed plugin {title}")
    return {"ok": True}


def mr_update_items(typ, loader, gv):
    d = type_dir(typ)
    hashes = {}
    for it in mr_files(typ):
        if it["enabled"]:
            hashes[sha512_file(os.path.join(d, it["name"]))] = it["name"]
    if not hashes:
        return {"items": []}
    body = {"hashes": list(hashes), "algorithm": "sha512"}
    cur = http_json(f"{MR}/version_files", body, "POST")
    lat = http_json(f"{MR}/version_files/update", dict(body, loaders=LOADERS.get(loader, [loader]), **({"game_versions": [gv]} if gv else {})), "POST")
    ids = sorted({v["project_id"] for v in cur.values()})
    titles = {}
    if ids:
        for p in http_json(f"{MR}/projects?" + urllib.parse.urlencode({"ids": json.dumps(ids)})):
            titles[p["id"]] = p["title"]
    out = []
    with _plugin_state_lock:
        ignored = set(plugin_state_load()["ignored_updates"]) if typ == "plugin" else set()
    for hs, name in hashes.items():
        c, l = cur.get(hs), lat.get(hs)
        if not c:
            out.append({"file": name, "known": False})
            continue
        up = bool(l and l["id"] != c["id"] and l["date_published"] > c["date_published"])
        out.append({"file": name, "known": True, "title": titles.get(c["project_id"], name), "current": c.get("version_number"),
                    "latest": l.get("version_number") if l else None, "update": up, "version_id": l["id"] if up else None,
                    "project_id": c["project_id"], "ignored": c["project_id"] in ignored or name in ignored})
    return {"items": out}


def auto_plugin_check(job, settings):
    try:
        gv = SERVER.mc_version or detect_version()
        result = mr_update_items("plugin", settings.get("plugin_update_loader", "paper"), gv)
        excluded = set(settings.get("plugin_update_exclusions", []))
        queued = {base_name(name) for item in queue_load() if item["type"] == "plugin"
                  for name in item.get("replaces", [])}
        available = [item for item in result["items"] if item.get("update") and
                     not item.get("ignored") and
                     item.get("project_id") not in excluded and item["file"] not in excluded and
                     base_name(item["file"]) not in queued]
        with _cfg_lock:
            c = load_cfg()
            c["plugin_update_available"] = len(available)
            c["plugin_update_error"] = ""
            save_cfg(c)
        if not settings.get("plugin_auto_queue"):
            return f"Checked plugins: {len(available)} update{'s' if len(available) != 1 else ''} available"

        failed = []
        for i, item in enumerate(available):
            try:
                v = http_json(f"{MR}/version/{item['version_id']}")
                name, queued = mr_install_version(v, "plugin", item["title"], job,
                                                   replace=item["file"], mode="queue")
                SERVER.add(f"[panel] Automatically {'queued' if queued else 'installed'} plugin update: {name}")
            except Exception as e:
                failed.append(f"{item['title']}: {e}")
            job["progress"] = (i + 1) / max(len(available), 1)
        if failed:
            raise ApiError("Automatic plugin updates failed: " + "; ".join(failed))
        return f"Checked plugins and processed {len(available)} automatic update{'s' if len(available) != 1 else ''}"
    except Exception as e:
        with _cfg_lock:
            c = load_cfg()
            c["plugin_update_error"] = str(e)[:500]
            save_cfg(c)
        raise
    finally:
        _AUTO_UPDATE_LOCK.release()


@route("GET", "/api/mr/updates")
def mr_updates(h, q, b):
    return mr_update_items(q.get("type", "plugin"), q.get("loader", "paper"), q.get("version", ""))


@route("POST", "/api/mr/update")
def mr_update(h, q, b):
    typ, file, vid = b.get("type", "plugin"), os.path.basename(str(b.get("file", ""))), str(b.get("version_id", ""))
    if not re.fullmatch(r"[\w\-]+", vid):
        raise ApiError("Bad version")
    title = b.get("title") or file

    def work(job):
        v = http_json(f"{MR}/version/{vid}")
        name, queued = mr_install_version(v, typ, title, job, replace=file, mode=b.get("mode", ""))
        return f"Queued {title} ({name}) for the next restart" if queued else f"Updated {title} ({name})"
    run_job(f"Update {title}", work)
    return {"ok": True}


@route("POST", "/api/mr/update-all")
def mr_update_all(h, q, b):
    typ = b.get("type", "plugin")
    items = b.get("items")
    if typ not in QUEUE_TYPES or not isinstance(items, list) or not items or len(items) > 100:
        raise ApiError("Choose between 1 and 100 plugin or mod updates")
    updates = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ApiError("Invalid update entry")
        file = str(item.get("file", ""))
        version_id = str(item.get("version_id", ""))
        title = str(item.get("title") or file)
        if file != os.path.basename(file) or not re.fullmatch(r"[\w.\-]+\.jar", file):
            raise ApiError("Invalid plugin filename")
        if not re.fullmatch(r"[\w\-]+", version_id):
            raise ApiError("Invalid update version")
        if file in seen:
            raise ApiError("Duplicate plugin in update list")
        seen.add(file)
        updates.append((file, version_id, title))

    def work(job):
        complete, failed = [], []
        for i, (file, version_id, title) in enumerate(updates):
            try:
                v = http_json(f"{MR}/version/{version_id}")
                _, queued = mr_install_version(v, typ, title, replace=file, mode=b.get("mode", ""))
                complete.append(f"{title} ({'queued' if queued else 'updated'})")
            except Exception as e:
                failed.append(f"{title}: {e}")
            job["progress"] = (i + 1) / len(updates)
            job["message"] = f"Updated {i + 1} of {len(updates)}"
        if failed:
            raise ApiError("Completed: " + (", ".join(complete) or "none") + ". Failed: " + "; ".join(failed))
        return f"Completed {len(complete)} update{'s' if len(complete) != 1 else ''}: " + ", ".join(complete)

    run_job(f"Update {len(updates)} plugins", work)
    return {"ok": True}


@route("GET", "/api/mr/history")
def mr_history(h, q, b):
    typ = q.get("type", "plugin")
    if typ not in QUEUE_TYPES:
        raise ApiError("Choose plugins or mods")
    with _history_lock:
        entries = update_history()
    return {"items": [{
        "id": item["id"], "type": item["type"], "name": item["name"], "title": item["title"],
        "old_version": item.get("old_version", ""), "new_version": item.get("new_version", ""),
        "created": item["created"], "rollback_available": bool(item.get("previous")),
    } for item in entries if item.get("type") == typ][:100]}


@route("POST", "/api/mr/rollback")
def mr_rollback(h, q, b):
    ident = str(b.get("id", ""))
    if not re.fullmatch(r"[a-f0-9]{12}", ident):
        raise ApiError("Invalid update history entry")
    with _history_lock:
        entry = next((x for x in update_history() if x.get("id") == ident), None)
    if not entry or entry.get("type") not in QUEUE_TYPES or not entry.get("previous"):
        raise ApiError("Update history entry not found", 404)
    old = entry["previous"][0]
    archive_root = os.path.realpath(os.path.join(queue_root(), "history", ident))
    archive = os.path.realpath(os.path.join(queue_root(), old.get("path", "")))
    try:
        inside_archive = os.path.commonpath((os.path.normcase(archive_root), os.path.normcase(archive))) == os.path.normcase(archive_root)
    except ValueError:
        inside_archive = False
    if not inside_archive or not os.path.isfile(archive):
        raise ApiError("The saved plugin version is missing", 404)
    old_name = valid_name(str(old.get("name", "")))
    if not old_name.lower().endswith(".jar"):
        raise ApiError("Saved plugin filename is invalid", 500)
    typ = entry["type"]
    directory = type_dir(typ)
    candidates = []
    project_id = entry.get("project_id")
    if project_id:
        with _reg_lock:
            registered = reg_load().get(typ, {})
        candidates = [base_name(name) for name, metadata in registered.items()
                      if metadata.get("project_id") == project_id and name == os.path.basename(name)]
    elif entry.get("ident") and os.path.isdir(directory):
        candidates = [name for name in os.listdir(directory)
                      if base_name(name).lower().endswith(".jar") and
                      jar_id(os.path.join(directory, name), typ) == entry["ident"]]
    if not candidates:
        current_name = str(entry.get("installed_name") or entry.get("name", ""))
        candidates = [current_name] if current_name == os.path.basename(current_name) else []
    current_names = []
    for candidate in candidates:
        for name in (candidate, candidate + ".disabled"):
            if os.path.isfile(os.path.join(directory, name)):
                current_names.append(name)
    if not current_names:
        raise ApiError("The currently installed plugin file was not found", 404)
    temp = temp_jar_path()
    try:
        shutil.copy2(archive, temp)
        metadata = old.get("metadata") or {
            "title": entry.get("title", old_name), "version": old.get("version", "")
        }
        queued = commit_jar(typ, temp, old_name, current_names, metadata, b.get("mode", ""))
    finally:
        discard(temp)
    SERVER.add(f"[panel] {'Queued' if queued else 'Rolled back'} plugin update: {entry.get('title', old_name)}")
    return {"ok": True, "queued": queued, "name": old_name}


# ---- users
@route("GET", "/api/roles")
def roles_list(h, q, b):
    return {"items": load_cfg()["roles"], "permissions": list(PERMISSIONS)}


@route("POST", "/api/roles")
def roles_save(h, q, b):
    config = load_cfg()
    action = b.get("action", "save")
    name = str(b.get("name", "")).strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", name) or name == "owner":
        raise ApiError("Role names must be 2-32 lowercase letters, numbers, underscores or hyphens")
    roles = config["roles"]
    if action == "delete":
        if name in DEFAULT_ROLES:
            raise ApiError("Built-in roles cannot be deleted", 409)
        if name not in roles:
            raise ApiError("Role not found", 404)
        if any(user.get("role") == name for user in config["users"].values()):
            raise ApiError("Move or delete users assigned to this role first", 409)
        roles.pop(name)
    elif action == "save":
        permissions = b.get("permissions")
        if (not isinstance(permissions, list) or
                not all(isinstance(item, str) and item in PERMISSIONS for item in permissions)):
            raise ApiError("Choose valid permissions for this role")
        roles[name] = {"permissions": list(dict.fromkeys(permissions))}
    else:
        raise ApiError("Choose save or delete")
    config["roles"] = normalize_roles(roles)
    save_cfg(config)
    return {"ok": True, "items": config["roles"]}


@route("GET", "/api/users")
def users_list(h, q, b):
    config = load_cfg()
    expire_sessions()
    with _session_lock:
        counts = collections.Counter(s["name"] for s in SESSIONS.values())
    return {"items": [{"name": n, "role": u["role"], "disabled": bool(u.get("disabled")),
                       "totp_enabled": bool(u.get("totp_secret")), "sessions": counts[n]}
                      for n, u in sorted(config["users"].items())],
            "roles": config["roles"], "permissions": list(PERMISSIONS)}


@route("POST", "/api/users")
def users_save(h, q, b):
    name, role, pw = str(b.get("name", "")).strip().lower(), b.get("role"), str(b.get("password", ""))
    if not re.fullmatch(r"[a-z0-9_\-]{2,24}", name) or name == "owner":
        raise ApiError("Use 2-24 letters or numbers (not 'owner')")
    with _cfg_lock:
        c = load_cfg()
        users = dict(c["users"])
        if b.get("delete"):
            if name not in users:
                raise ApiError("Administrator not found", 404)
            users.pop(name)
        elif "disabled" in b:
            if not isinstance(b["disabled"], bool) or name not in users:
                raise ApiError("Choose an existing administrator and an enabled state")
            users[name]["disabled"] = b["disabled"]
        else:
            existing = users.get(name, {})
            if role not in c["roles"]:
                raise ApiError("Pick a valid administrator role")
            if not existing and len(pw) < 12:
                raise ApiError("New administrator passwords must be at least 12 characters")
            if pw and len(pw) < 12:
                raise ApiError("Password resets must use at least 12 characters")
            updated = {**existing, "role": role, "disabled": bool(existing.get("disabled", False))}
            if pw:
                salt = secrets.token_hex(16)
                updated.update({"pw_salt": salt, "pw_hash": hash_pw(pw, salt)})
                updated["disabled"] = False
            users[name] = updated
        c["users"] = users
        save_cfg(c)
    if b.get("delete") or b.get("disabled") is True or "password" in b or "role" in b:
        with _session_lock:
            for tok, session in list(SESSIONS.items()):
                if session["name"] == name:
                    SESSIONS.pop(tok, None)
    return {"ok": True}


# ---- scheduled tasks
TASK_TYPES = {"command", "restart", "backup", "plugin_check", "log_cleanup", "discord"}
TASK_RULES = {"always", "server_online", "server_offline", "maintenance"}


def whole_number(value, label):
    if isinstance(value, bool) or isinstance(value, float) and not value.is_integer():
        raise ApiError(f"{label} must be a whole number")
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        raise ApiError(f"{label} must be a whole number")


@route("GET", "/api/tasks")
def tasks_get(h, q, b):
    with _task_lock:
        data = task_store_load()
    return {"tasks": data["tasks"], "history": list(reversed(data["history"][-100:]))}


@route("POST", "/api/tasks")
def tasks_post(h, q, b):
    action = b.get("action", "save")
    task_id = str(b.get("id", ""))
    if action in ("delete", "toggle", "run"):
        with _task_lock:
            data = task_store_load()
            task = next((item for item in data["tasks"] if item.get("id") == task_id), None)
            if not task:
                raise ApiError("Scheduled task not found", 404)
            if action == "delete":
                data["tasks"] = [item for item in data["tasks"] if item.get("id") != task_id]
                task_store_save(data)
                return {"ok": True}
            if action == "toggle":
                enabled = b.get("enabled")
                if not isinstance(enabled, bool):
                    raise ApiError("Choose whether the task should be enabled")
                task["enabled"] = enabled
                if enabled and int(task.get("next_run", 0)) <= int(time.time()):
                    task["next_run"] = int(time.time()) + int(task["interval_minutes"]) * 60
                task["updated"] = int(time.time())
                task_store_save(data)
                return {"ok": True}
            task = dict(task)
        if not launch_scheduled_task(task, manual=True):
            raise ApiError("This task is already running", 409)
        return {"ok": True}
    if action != "save":
        raise ApiError("Unknown task action")
    if task_id and not re.fullmatch(r"[a-f0-9]{12}", task_id):
        raise ApiError("Invalid scheduled task ID")
    name = str(b.get("name", "")).strip()
    if not name or len(name) > 60 or re.search(r"[\x00-\x1f]", name):
        raise ApiError("Task names must be 1-60 characters and cannot contain control characters")
    kind = b.get("type")
    if not isinstance(kind, str) or kind not in TASK_TYPES:
        raise ApiError("Choose a supported task type")
    interval = whole_number(b.get("interval_minutes", 60), "Interval")
    retries = whole_number(b.get("retries", 0), "Retries")
    retry_delay = whole_number(b.get("retry_delay", 5), "Retry delay")
    if not 1 <= interval <= 10080 or not 0 <= retries <= 10 or not 1 <= retry_delay <= 1440:
        raise ApiError("Use an interval of 1-10080 minutes, 0-10 retries and a retry delay of 1-1440 minutes")
    rule = b.get("rule", "always")
    if not isinstance(rule, str) or rule not in TASK_RULES:
        raise ApiError("Choose a supported automation rule")
    enabled = b.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ApiError("Choose whether the task should be enabled")
    window_start, window_end = str(b.get("window_start", "")), str(b.get("window_end", ""))
    if bool(window_start) != bool(window_end) or (window_start and
            (not valid_hhmm(window_start) or not valid_hhmm(window_end) or window_start == window_end)):
        raise ApiError("Choose a valid start and end for the maintenance window")
    task = {
        "id": task_id or uuid.uuid4().hex[:12],
        "name": name, "type": kind, "interval_minutes": interval,
        "enabled": enabled, "rule": rule,
        "window_start": window_start, "window_end": window_end,
        "retries": retries, "retry_delay": retry_delay, "retry_count": 0,
    }
    if kind == "command":
        command = str(b.get("command", "")).strip()
        command = command[1:] if command.startswith("/") else command
        if not command or len(command) > 256 or re.search(r"[\r\n\x00]", command):
            raise ApiError("Enter a server command of 1-256 characters on one line")
        task["command"] = command
    elif kind == "backup":
        backup_type = b.get("backup_type", "full")
        if backup_type not in BACKUP_TYPES:
            raise ApiError("Choose a full, world-only or configuration-only backup")
        task["backup_type"] = backup_type
    elif kind == "log_cleanup":
        retention_days = whole_number(b.get("retention_days", 30), "Log retention")
        if not 1 <= retention_days <= 3650:
            raise ApiError("Log retention must be between 1 and 3650 days")
        task["retention_days"] = retention_days
    elif kind == "discord":
        message = str(b.get("message", "")).strip()
        if not message or len(message) > 1900 or "\x00" in message:
            raise ApiError("Enter a Discord announcement of 1-1900 characters")
        task["message"] = message
    now = int(time.time())
    with _task_lock:
        data = task_store_load()
        old = next((item for item in data["tasks"] if item.get("id") == task["id"]), None)
        if task_id and not old:
            raise ApiError("Scheduled task not found", 404)
        if not old and len(data["tasks"]) >= 100:
            raise ApiError("The task limit of 100 has been reached")
        if any(item.get("id") != task["id"] and item.get("name", "").casefold() == name.casefold()
               for item in data["tasks"]):
            raise ApiError("A task with that name already exists")
        task["created"] = old.get("created", now) if old else now
        task["updated"] = now
        task["last_run"] = old.get("last_run") if old else None
        task["next_run"] = now + interval * 60
        if old:
            data["tasks"] = [task if item.get("id") == task["id"] else item for item in data["tasks"]]
        else:
            data["tasks"].append(task)
        task_store_save(data)
    return {"ok": True, "id": task["id"]}


# ---- players
PLAYER_CMDS = {"kick": "kick", "ban": "ban", "unban": "pardon", "op": "op", "deop": "deop",
               "allow": "whitelist add", "unallow": "whitelist remove"}
PLAYER_NAME_RE = re.compile(r"[A-Za-z0-9_]{1,16}")
_player_lock = threading.RLock()
PLAYER_STATE_NAME = "player-management.json"


def player_names(file):
    try:
        with open(os.path.join(server_dir(), file), encoding="utf-8") as f:
            entries = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read {file}: {e}", 500)
    if not isinstance(entries, list) or any(not isinstance(item, dict) or not isinstance(item.get("name"), str)
                                            for item in entries):
        raise ApiError(f"{file} has an invalid format", 500)
    return sorted(item["name"] for item in entries)


def player_store_load():
    path = os.path.join(server_dir(), PLAYER_STATE_NAME)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"profiles": {}, "punishments": []}
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read player records: {e}", 500)
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict) or not isinstance(data.get("punishments"), list):
        raise ApiError("Player records have an invalid format", 500)
    if any(not isinstance(profile, dict) or not isinstance(profile.get("name"), str)
           for profile in data["profiles"].values()) or any(not isinstance(item, dict) for item in data["punishments"]):
        raise ApiError("Player records contain an invalid entry", 500)
    return data


def player_store_save(data):
    path = os.path.join(server_dir(), PLAYER_STATE_NAME)
    atomic_write_json(path, data)


def player_profile_key(name, player_uuid=None):
    return player_uuid.lower() if player_uuid else "name:" + name.casefold()


def player_get_profile(data, name, player_uuid=None, create=False):
    profiles = data["profiles"]
    key = player_profile_key(name, player_uuid)
    profile = profiles.get(key)
    if profile is None and player_uuid:
        old_key = "name:" + name.casefold()
        profile = profiles.pop(old_key, None)
        if profile:
            profiles[key] = profile
    if profile is None:
        profile = next((item for item in profiles.values()
                        if item.get("name", "").casefold() == name.casefold()), None)
        if profile and player_uuid:
            old_key = next(k for k, item in profiles.items() if item is profile)
            profiles.pop(old_key)
            profiles[key] = profile
    if profile is None and create:
        profile = {"name": name, "uuid": player_uuid, "first_join": None, "last_seen": None,
                   "playtime_seconds": 0, "joined_at": None, "username_history": [], "notes": ""}
        profiles[key] = profile
    if profile is not None and player_uuid:
        profile["uuid"] = player_uuid.lower()
    return profile


def record_player_join(name, player_uuid=None, now=None):
    now = int(time.time() if now is None else now)
    with _player_lock:
        data = player_store_load()
        profile = player_get_profile(data, name, player_uuid, create=True)
        if profile["name"] != name:
            names = profile.get("username_history", [])
            if not names or names[-1] != profile["name"]:
                names.append(profile["name"])
            profile["username_history"] = names[-20:]
        names = profile.setdefault("username_history", [])
        if not names or names[-1] != name:
            names.append(name)
        profile["username_history"] = names[-20:]
        profile["name"] = name
        profile["first_join"] = profile.get("first_join") or now
        profile["last_seen"] = now
        profile["joined_at"] = now
        player_store_save(data)


def record_player_leave(name, now=None):
    now = int(time.time() if now is None else now)
    with _player_lock:
        data = player_store_load()
        profile = player_get_profile(data, name)
        if not profile:
            return
        joined_at = profile.get("joined_at")
        if joined_at:
            profile["playtime_seconds"] = int(profile.get("playtime_seconds", 0)) + max(0, now - int(joined_at))
        profile["joined_at"] = None
        profile["last_seen"] = now
        player_store_save(data)


def expire_player_punishments(now=None):
    now = int(time.time() if now is None else now)
    if not SERVER.running():
        return
    with _player_lock:
        data = player_store_load()
        changed = False
        for punishment in data["punishments"]:
            if punishment.get("status") != "active" or not punishment.get("expires") or int(punishment["expires"]) > now:
                continue
            command = "pardon" if punishment["type"] in ("ban", "tempban") else "unmute"
            try:
                SERVER.send(f"{command} {punishment['player']}")
            except ApiError as e:
                SERVER.add(f"[panel] Could not expire {punishment['type']} for {punishment['player']}: {e}")
                continue
            punishment["status"] = "expired"
            punishment["expired"] = now
            changed = True
        if changed:
            player_store_save(data)


@route("GET", "/api/players")
def players_get(h, q, b):
    online = sorted(SERVER.players)
    ops, whitelist, banned = (player_names("ops.json"), player_names("whitelist.json"),
                              player_names("banned-players.json"))
    data = player_store_load()
    known = {name.casefold(): name for name in online + ops + whitelist + banned}
    cached_uuids = {}
    try:
        with open(os.path.join(server_dir(), "usercache.json"), encoding="utf-8") as f:
            for entry in json.load(f):
                if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                    known[entry["name"].casefold()] = entry["name"]
                    if isinstance(entry.get("uuid"), str):
                        cached_uuids[entry["name"].casefold()] = entry["uuid"]
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError) as e:
        raise ApiError(f"Could not read the server player cache: {e}", 500)
    for profile in data["profiles"].values():
        if profile.get("name"):
            known[profile["name"].casefold()] = profile["name"]
    search = str(q.get("search", "")).strip().casefold()
    filter_by = q.get("filter", "all")
    if filter_by not in ("all", "online", "offline", "banned", "whitelist", "operators"):
        raise ApiError("Choose a supported player filter")
    profiles = []
    for name in known.values():
        profile = player_get_profile(data, name) or {}
        is_online = name in online
        is_banned, is_whitelisted, is_op = name in banned, name in whitelist, name in ops
        if filter_by == "online" and not is_online or filter_by == "offline" and is_online:
            continue
        if filter_by == "banned" and not is_banned or filter_by == "whitelist" and not is_whitelisted:
            continue
        if filter_by == "operators" and not is_op:
            continue
        item = {"name": name, "uuid": profile.get("uuid") or cached_uuids.get(name.casefold()), "first_join": profile.get("first_join"),
                "last_seen": profile.get("last_seen"), "playtime_seconds": int(profile.get("playtime_seconds", 0)),
                "username_history": profile.get("username_history", []), "notes": profile.get("notes", ""),
                "online": is_online, "banned": is_banned, "whitelisted": is_whitelisted, "operator": is_op}
        if search and search not in " ".join((name, str(item["uuid"] or ""), item["notes"], " ".join(item["username_history"]))).casefold():
            continue
        profiles.append(item)
    profiles.sort(key=lambda item: (not item["online"], -(item["last_seen"] or 0), item["name"].casefold()))
    return {"online": online, "ops": ops, "whitelist": whitelist, "banned": banned,
            "profiles": profiles[:500],
            "punishments": list(reversed(data["punishments"][-200:]))}


@route("POST", "/api/players")
def players_post(h, q, b):
    action, name = b.get("action"), str(b.get("name", "")).strip()
    if not isinstance(action, str):
        raise ApiError("Choose a supported player action")
    if action == "bulk_whitelist":
        names = b.get("names")
        mode = b.get("mode")
        if mode not in ("allow", "unallow") or not isinstance(names, list) or not 1 <= len(names) <= 100:
            raise ApiError("Choose 1-100 player names and whether to add or remove them")
        unique = list(dict.fromkeys(str(player).strip() for player in names))
        if any(not PLAYER_NAME_RE.fullmatch(player) for player in unique):
            raise ApiError("One or more player names are invalid")
        for player in unique:
            SERVER.send(f"{PLAYER_CMDS[mode]} {player}")
        return {"ok": True, "count": len(unique)}
    if action == "notes":
        if not PLAYER_NAME_RE.fullmatch(name):
            raise ApiError("Enter a valid player name")
        notes = str(b.get("notes", ""))
        if len(notes) > 2000 or "\x00" in notes:
            raise ApiError("Player notes must be 2000 characters or fewer")
        with _player_lock:
            data = player_store_load()
            profile = player_get_profile(data, name, create=True)
            profile["notes"] = notes
            player_store_save(data)
        return {"ok": True}
    if action == "revoke":
        punishment_id = str(b.get("id", ""))
        with _player_lock:
            data = player_store_load()
            punishment = next((item for item in data["punishments"] if item.get("id") == punishment_id), None)
            if not punishment or punishment.get("status") != "active":
                raise ApiError("Active punishment not found", 404)
            if punishment["type"] in ("ban", "tempban"):
                SERVER.send(f"pardon {punishment['player']}")
            elif punishment["type"] in ("mute", "tempmute"):
                SERVER.send(f"unmute {punishment['player']}")
            else:
                raise ApiError("This action cannot be revoked")
            punishment["status"] = "revoked"
            punishment["revoked"] = int(time.time())
            player_store_save(data)
        return {"ok": True}
    if action in ("mute", "tempmute", "tempban", "kick", "ban"):
        if not PLAYER_NAME_RE.fullmatch(name):
            raise ApiError("Enter a valid player name")
        reason = str(b.get("reason", "")).strip()
        if len(reason) > 200 or re.search(r"[\r\n\x00]", reason):
            raise ApiError("Reasons must be 200 characters or fewer on one line")
        duration, expires = None, None
        if action in ("tempmute", "tempban"):
            duration = whole_number(b.get("duration_minutes", 0), "Duration")
            if not 1 <= duration <= 525600:
                raise ApiError("Temporary punishments must last between 1 minute and 1 year")
            expires = int(time.time()) + duration * 60
        commands = {"kick": "kick", "ban": "ban", "tempban": "ban", "mute": "mute", "tempmute": "mute"}
        command = f"{commands[action]} {name}"
        if reason and action in ("kick", "ban", "tempban"):
            command += " " + reason
        SERVER.send(command)
        with _player_lock:
            data = player_store_load()
            profile = player_get_profile(data, name, create=True)
            actor = h._user()[0] if getattr(h, "_user", None) and h._user() else "admin"
            data["punishments"].append({"id": uuid.uuid4().hex[:12], "player": name,
                "uuid": profile.get("uuid"), "type": action, "reason": reason, "created": int(time.time()),
                "expires": expires, "status": "active", "actor": actor})
            data["punishments"] = data["punishments"][-1000:]
            player_store_save(data)
        return {"ok": True}
    if action not in PLAYER_CMDS or not PLAYER_NAME_RE.fullmatch(name):
        raise ApiError("Enter a valid player name")
    if action in ("op", "deop") and h.role != "owner":
        raise ApiError("Only the owner can change operators", 403)
    SERVER.send(f"{PLAYER_CMDS[action]} {name}")
    if action in ("unban",):
        with _player_lock:
            data = player_store_load()
            for punishment in data["punishments"]:
                if punishment.get("player", "").casefold() == name.casefold() and punishment.get("type") in ("ban", "tempban") and punishment.get("status") == "active":
                    punishment["status"] = "revoked"
                    punishment["revoked"] = int(time.time())
            player_store_save(data)
    return {"ok": True}


# ---- discord settings (secrets are never sent back to the browser)
@route("GET", "/api/discord")
def discord_get(h, q, b):
    c = load_cfg()
    with _discord_state_lock:
        delivery = discord_delivery_load()
    return {"webhook_set": bool(c["discord_webhook"]), "token_set": bool(c["discord_token"]),
            "channel": c["discord_channel"], "changelog_webhook_set": bool(c["discord_changelog_webhook"]),
            "changelog_channel": c["discord_changelog_channel"],
            "plugin_install_template": c["discord_plugin_install_template"],
            "plugin_update_template": c["discord_plugin_update_template"],
            "events": c["discord_events"], "all": EVENTS,
            "event_channels": c.get("discord_event_channels", {}),
            "embed_enabled": c.get("discord_embed_enabled", False),
            "embed_title": c.get("discord_embed_title", "Cherry Server Panel"),
            "embed_footer": c.get("discord_embed_footer", ""),
            "embed_color": c.get("discord_embed_color", "#eb87aa"),
            "performance_tps_threshold": c.get("discord_performance_tps_threshold", 18),
            "performance_mspt_threshold": c.get("discord_performance_mspt_threshold", 50),
            "performance_cooldown": c.get("discord_performance_cooldown", 900),
            "bot": discord_bot_status(),
            "delivery": {"pending": len(delivery["pending"]), "failed": delivery["failed"][:20]}}


@route("POST", "/api/discord")
def discord_save(h, q, b):
    rules = {"webhook": r"https://(ptb\.|canary\.)?discord(app)?\.com/api/webhooks/\d+/[\w\-]+",
             "token": r"[\w\-.]{40,}", "channel": r"\d{15,22}",
             "changelog_webhook": r"https://(ptb\.|canary\.)?discord(app)?\.com/api/webhooks/\d+/[\w\-]+",
             "changelog_channel": r"\d{15,22}"}
    destinations = {"webhook": "discord_webhook", "token": "discord_token", "channel": "discord_channel",
                    "changelog_webhook": "discord_changelog_webhook", "changelog_channel": "discord_changelog_channel"}
    allowed_placeholders = {"plugin", "old_version", "new_version", "timestamp"}
    with _cfg_lock:
        c = load_cfg()
        for k, rule in rules.items():
            v = str(b.get(k, "")).strip()
            if v and not re.fullmatch(rule, v):
                raise ApiError(f"That {k} doesn't look right")
            if v:
                c[destinations[k]] = v
        if b.get("clear"):
            c["discord_webhook"] = c["discord_token"] = c["discord_channel"] = ""
            c["discord_changelog_webhook"] = c["discord_changelog_channel"] = ""
            c["discord_event_channels"] = {}
        for field in ("plugin_install_template", "plugin_update_template"):
            config_key = "discord_" + field
            template = str(b.get(field, c[config_key])).strip()
            placeholders = set(re.findall(r"\{([a-z_]+)\}", template))
            if not template or len(template) > 500 or placeholders - allowed_placeholders or ("{" in re.sub(r"\{[a-z_]+\}", "", template) or "}" in re.sub(r"\{[a-z_]+\}", "", template)):
                raise ApiError(f"Invalid {field.replace('_', ' ')}")
            c[config_key] = template
        selected_events = b.get("events", c["discord_events"])
        if not isinstance(selected_events, list) or not all(isinstance(e, str) and e in EVENTS for e in selected_events):
            raise ApiError("Choose valid Discord notification events")
        c["discord_events"] = list(dict.fromkeys(selected_events))
        if not b.get("clear") and "event_channels" in b:
            event_channels = b["event_channels"]
            if not isinstance(event_channels, dict):
                raise ApiError("Event channel overrides must be an object")
            clean_channels = {}
            for event, channel in event_channels.items():
                if event not in EVENTS or not isinstance(channel, str):
                    raise ApiError("Invalid event channel override")
                channel = channel.strip()
                if channel and not re.fullmatch(r"\d{15,22}", channel):
                    raise ApiError(f"Invalid channel ID for {event}")
                if channel:
                    clean_channels[event] = channel
            c["discord_event_channels"] = clean_channels
        embed_enabled = b.get("embed_enabled", c.get("discord_embed_enabled", False))
        if not isinstance(embed_enabled, bool):
            raise ApiError("Choose whether Discord embeds are enabled")
        c["discord_embed_enabled"] = embed_enabled
        title = str(b.get("embed_title", c.get("discord_embed_title", ""))).strip()
        footer = str(b.get("embed_footer", c.get("discord_embed_footer", ""))).strip()
        color = str(b.get("embed_color", c.get("discord_embed_color", "#eb87aa"))).strip()
        if len(title) > 256 or len(footer) > 2048 or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ApiError("Embed title, footer or colour is invalid")
        c["discord_embed_title"], c["discord_embed_footer"], c["discord_embed_color"] = title, footer, color
        try:
            tps_threshold = float(b.get("performance_tps_threshold", c.get("discord_performance_tps_threshold", 18)))
            mspt_threshold = float(b.get("performance_mspt_threshold", c.get("discord_performance_mspt_threshold", 50)))
            cooldown = int(b.get("performance_cooldown", c.get("discord_performance_cooldown", 900)))
        except (TypeError, ValueError, OverflowError):
            raise ApiError("Performance thresholds must be numbers and cooldown must be whole seconds")
        if not 0 <= tps_threshold <= 20 or not 1 <= mspt_threshold <= 10000 or not 60 <= cooldown <= 86400:
            raise ApiError("Use TPS 0-20, MSPT 1-10000 and a cooldown of 60-86400 seconds")
        c["discord_performance_tps_threshold"] = tps_threshold
        c["discord_performance_mspt_threshold"] = mspt_threshold
        c["discord_performance_cooldown"] = cooldown
        c["discord_events_version"] = 4
        save_cfg(c)
    if b.get("clear"):
        discord_bot_stop()
    return {"ok": True}


@route("POST", "/api/discord/start")
def discord_start(h, q, b):
    token = str(b.get("token", "")).strip()
    with _cfg_lock:
        c = load_cfg()
        if token:
            if not re.fullmatch(r"[\w\-.]{40,}", token):
                raise ApiError("That bot token doesn't look right")
            c["discord_token"] = token
            save_cfg(c)
        else:
            token = c.get("discord_token", "")
    if not token:
        raise ApiError("Enter a Discord bot token")
    return {"ok": True, "bot": discord_bot_start(token)}


@route("GET", "/api/discord/status")
def discord_status(h, q, b):
    return discord_bot_status()


@route("POST", "/api/discord/test")
def discord_test(h, q, b):
    event = b.get("event", "")
    if event and (not isinstance(event, str) or event not in EVENTS):
        raise ApiError("Choose a supported notification event")
    discord_send("🌸 Test message from Cherry Server Panel", event)
    return {"ok": True}


@route("POST", "/api/discord/retry")
def discord_retry(h, q, b):
    key = str(b.get("key", ""))
    with _discord_state_lock:
        data = discord_delivery_load()
        failed = next((item for item in data["failed"] if item.get("key") == key), None)
        if not failed:
            raise ApiError("Failed Discord notification not found", 404)
        if len(data["pending"]) >= 500:
            raise ApiError("Discord notification queue is full; retry later", 409)
        data["failed"] = [item for item in data["failed"] if item.get("key") != key]
        data["pending"].append({
            "key": key, "event": failed["event"], "text": failed["text"],
            "created": int(time.time()), "attempts": 0, "next_attempt": int(time.time()),
        })
        discord_delivery_save(data)
    schedule_discord_dispatch()
    return {"ok": True}


# ---- customization (own file, which panel updates never write)
CUSTOM_PATH = os.path.join(BASE, "panel_custom.json")
COLOR_KEYS = ("accent", "accent-ink", "bg", "panel", "panel2", "line", "text", "muted", "petal")
TEXT_LIMITS = {"name": 40, "subtitle": 40, "welcome": 80, "css": 20000}


@route("GET", "/api/theme", open=True)  # open so the login page is styled too
def theme_get(h, q, b):
    try:
        with open(CUSTOM_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


@route("POST", "/api/custom")
def theme_save(h, q, b):
    out = {k: str(b.get(k, "")).strip()[:n] for k, n in TEXT_LIMITS.items()}
    colors = b.get("colors") or {}
    out["colors"] = {k: v for k, v in colors.items() if k in COLOR_KEYS and re.fullmatch(r"#[0-9a-fA-F]{6}", str(v))}
    for k in ("logo", "background"):
        v = str(b.get(k, ""))
        if v and (len(v) > 3_000_000 or not re.fullmatch(r"data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+", v)):
            raise ApiError("Images must be PNG, JPG, GIF or WEBP and under 2 MB")
        out[k] = v
    out["no_petals"] = bool(b.get("no_petals"))
    with _cfg_lock:
        atomic_write_json(CUSTOM_PATH, out)
    return {"ok": True}


# ---- backups
@route("GET", "/api/backups")
def bk_list(h, q, b):
    return {"items": list_backups(), "running": BACKUP_LOCK.locked(), **backup_status()}

@route("GET", "/api/backups/preview")
def bk_preview(h, q, b):
    p = bk_path(q.get("name"))
    return backup_preview(p, q.get("q", ""))


def bk_path(name):
    if not re.fullmatch(r"[\w.\- ]+\.zip", str(name)):
        raise ApiError("Bad backup name")
    p = os.path.join(BACKUP_DIR, name)
    if not os.path.isfile(p):
        raise ApiError("Backup not found", 404)
    return p


def backup_index(path):
    try:
        with zipfile.ZipFile(path, "r") as archive:
            metadata = {}
            if archive.comment:
                try:
                    metadata = json.loads(archive.comment.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    raise ApiError("Backup metadata is invalid")
                if not isinstance(metadata, dict):
                    raise ApiError("Backup metadata is invalid")
            backup_type = metadata.get("type", "full")
            if backup_type not in BACKUP_TYPES:
                raise ApiError("Backup type is invalid")
            entries = []
            seen = set()
            for info in archive.infolist():
                member = backup_member_name(info.filename.rstrip("/") if info.is_dir() else info.filename)
                if info.is_dir():
                    continue
                if member in seen:
                    raise ApiError("Backup contains duplicate file paths")
                seen.add(member)
                entries.append({"path": member, "size": info.file_size})
            if not entries:
                raise ApiError("Backup contains no files")
            return {"type": backup_type, "verified": metadata.get("verified"),
                    "created": metadata.get("created"), "label": metadata.get("label")}, entries
    except zipfile.BadZipFile as e:
        raise ApiError(f"Backup is not a valid zip archive: {e}")


def verify_backup(path, job=None):
    try:
        with zipfile.ZipFile(path, "r") as archive:
            files = [info for info in archive.infolist() if not info.is_dir()]
            total = sum(info.file_size for info in files)
            processed = 0
            for index, info in enumerate(files):
                with archive.open(info) as source:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        processed += len(chunk)
                        if job is not None and total:
                            job["progress"] = processed / total
                if job is not None and not total:
                    job["progress"] = (index + 1) / max(len(files), 1)
            if job is not None:
                job["progress"] = 1
    except zipfile.BadZipFile as e:
        raise ApiError(f"Backup verification failed: {e}")
    return "Backup verified"


def backup_preview(path, query=""):
    metadata, entries = backup_index(path)
    backup_type = metadata["type"]
    try:
        current = {rel_of(fp) for fp in backup_files(server_dir(), backup_type)}
    except ApiError:
        current = set()
    paths = {entry["path"] for entry in entries}
    filtered = [entry for entry in entries if query.casefold() in entry["path"].casefold()]
    items = [{"path": entry["path"], "size": entry["size"],
              "state": "replace" if entry["path"] in current else "new"}
             for entry in filtered[:300]]
    return {"name": os.path.basename(path), "type": backup_type,
            "verified": metadata["verified"], "total": len(entries),
            "new": len(paths - current), "replace": len(paths & current),
            "remove": len(current - paths) if backup_type == "full" else 0,
            "query": query, "items": items, "more": len(filtered) > len(items)}


def restore_backup_file(path, destination, job=None):
    metadata, entries = backup_index(path)
    member = backup_member_name(destination)
    if member not in {entry["path"] for entry in entries}:
        raise ApiError("That file is not present in the selected backup", 404)
    verify_backup(path, job)
    with zipfile.ZipFile(path, "r") as archive:
        info = next(info for info in archive.infolist()
                    if not info.is_dir() and backup_member_name(info.filename) == member)
        target = safe_path(member)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        part = target + "." + uuid.uuid4().hex[:8] + ".restoring"
        try:
            with archive.open(info) as source, open(part, "wb") as output:
                shutil.copyfileobj(source, output)
            if os.path.isfile(target) and not os.access(target, os.W_OK):
                _make_writable(target)
            os.replace(part, target)
        finally:
            if os.path.exists(part):
                os.remove(part)
    if job is not None:
        job["progress"] = 1
    return f"Restored {member}"


def restore_backup(path, job=None):
    metadata, entries = backup_index(path)
    verify_backup(path, job)
    if metadata["type"] == "full":
        wanted = {entry["path"] for entry in entries}
        try:
            existing = backup_files(server_dir(), "full")
        except ApiError:
            existing = []
        extras = [fp for fp in existing if rel_of(fp) not in wanted]
        for i, fp in enumerate(extras):
            remove_path(fp)
            if job is not None:
                job["progress"] = (i + 1) / max(len(extras) + len(entries), 1)
    safe_extract(path, server_dir(), job)
    return f"Restored {metadata['type']} backup"


@route("POST", "/api/backups/create")
def bk_create(h, q, b):
    if BACKUP_LOCK.locked():
        raise ApiError("A backup or restore operation is already running", 409)
    backup_type = b.get("type", "full")
    if backup_type not in BACKUP_TYPES:
        raise ApiError("Choose a full, world-only or configuration-only backup")
    run_job(f"{backup_type.title()} backup", lambda j: make_backup("manual", j, backup_type))
    return {"ok": True}

@route("POST", "/api/backups/verify")
def bk_verify(h, q, b):
    p = bk_path(b.get("name"))
    run_job("Verify backup", lambda j: verify_backup(p, j))
    return {"ok": True}


@route("POST", "/api/backups/delete")
def bk_delete(h, q, b):
    if BACKUP_LOCK.locked():
        raise ApiError("Wait for the current backup or restore operation to finish.", 409)
    os.remove(bk_path(b.get("name")))
    return {"ok": True}


@route("GET", "/api/backups/download")
def bk_download(h, q, b):
    p = bk_path(q.get("name"))
    send_stream(h, open(p, "rb"), os.path.getsize(p), os.path.basename(p))


def run_backup_restore(title, action):
    if SERVER.running():
        raise ApiError("Stop the server before restoring a backup", 409)

    def work(job):
        job["message"] = "Creating a safety backup first"
        make_backup("before-restore")
        if not BACKUP_LOCK.acquire(blocking=False):
            raise ApiError("Another backup operation started before restore; nothing was restored.", 409)
        try:
            if SERVER.running():
                raise ApiError("Stop the server before restoring a backup", 409)
            job["message"] = "Restoring from the selected backup"
            return action(job)
        finally:
            BACKUP_LOCK.release()

    run_job(title, work)


@route("POST", "/api/backups/restore")
def bk_restore(h, q, b):
    p = bk_path(b.get("name"))
    run_backup_restore("Restore backup", lambda job: restore_backup(p, job))
    return {"ok": True}


@route("POST", "/api/backups/restore-file")
def bk_restore_file(h, q, b):
    p = bk_path(b.get("name"))
    member = backup_member_name(b.get("path", ""))
    run_backup_restore(f"Restore {member}", lambda job: restore_backup_file(p, member, job))
    return {"ok": True}


# ---------------------------------------------------------------- main
def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


HTTPD, RESTART_PANEL = None, False


def panel_tls_context(config):
    if not config.get("https_enabled"):
        return None
    certfile, keyfile = config.get("https_certfile", ""), config.get("https_keyfile", "")
    if not certfile or not keyfile:
        raise ApiError("HTTPS is enabled but the certificate or private key path is missing", 500)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(certfile, keyfile)
    except (OSError, ssl.SSLError) as e:
        raise ApiError(f"Could not load the HTTPS certificate and key: {e}", 500)
    return context


class PanelServer(ThreadingHTTPServer):
    """Answers HTTP and, when a TLS context is set, HTTPS on the same port."""
    tls = None

    def finish_request(self, request, client_address):
        if not self.tls:
            return super().finish_request(request, client_address)
        try:
            request.settimeout(10)
            is_tls = request.recv(1, socket.MSG_PEEK) == b"\x16"  # first byte of a TLS handshake
            secured = self.tls.wrap_socket(request, server_side=True) if is_tls else request
            secured.settimeout(None)
        except OSError:
            return
        try:
            super().finish_request(secured, client_address)
        finally:
            if secured is not request:
                self.shutdown_request(secured)


RESTART_EXIT_CODE = 42


def supervise():
    """Run the panel in a child process and start a fresh one when it asks to restart.

    This process never runs the panel itself, so no old scheduler or monitor threads survive an update."""
    env = dict(os.environ, CHERRY_PANEL_CHILD="1")
    child = None
    signal.signal(signal.SIGTERM, lambda *a: child and child.terminate())
    while True:
        child = subprocess.Popen([sys.executable, os.path.join(BASE, "panel.py")], cwd=BASE, env=env)
        while True:
            try:
                code = child.wait()
                break
            except KeyboardInterrupt:  # the panel gets it too and shuts down cleanly
                pass
        if code != RESTART_EXIT_CODE:
            return code
        print("Restarting the updated panel...")


SERVICE_MODULES = (
    discord_integration,
    server_lifecycle,
    backup_management,
    task_scheduler,
    plugin_management,
)
SERVICE_IMPLEMENTATIONS = {}


def bind_service_runtime():
    for module in SERVICE_MODULES:
        module.bind_runtime(globals())


def bind_service_exports():
    for module in SERVICE_MODULES:
        for name in module._OWN_EXPORTS:
            implementation = getattr(module, name, None)
            if not isinstance(implementation, type(lambda: None)):
                continue
            SERVICE_IMPLEMENTATIONS[(module, name)] = implementation

            def delegate(*args, _module=module, _name=name, _implementation=implementation, **kwargs):
                _module.bind_runtime(globals(), preserve=_name)
                _module.__dict__[_name] = _implementation
                return _implementation(*args, **kwargs)

            globals()[name] = functools.wraps(implementation)(delegate)


bind_service_runtime()
bind_service_exports()


def main():
    global HTTPD
    configure_logging()
    initialize_server_profiles()
    try:
        recover_panel_jobs()
    except ApiError as e:
        _logger.exception("background_task_recovery_failed")
        SERVER.startup_diagnostic = f"Background task recovery failed: {e}"
    attached = SERVER.attach()
    try:
        if not attached:
            recover_startup_updates()
    except ApiError as e:
        _logger.exception("plugin_update_recovery_failed")
        SERVER.startup_diagnostic = f"Automatic update recovery failed: {e}"
    c = load_cfg()
    os.makedirs(server_dir(), exist_ok=True)
    if not attached:
        SERVER.load_tail()
    try:
        tls = panel_tls_context(c)
    except ApiError as e:
        print(f"\nCould not enable HTTPS: {e}")
        sys.exit(1)
    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=monitor, daemon=True).start()
    if c["auto_start"] and not attached:
        threading.Timer(2, SERVER.start_safe).start()
    try:
        httpd = PanelServer((c["host"], int(c["port"])), Handler)
    except OSError as e:
        print(f"\nCould not open port {c['port']}: {e}\nIs the panel already running? You can change the port in panel_config.json.")
        sys.exit(1)
    httpd.tls = tls
    httpd.daemon_threads = True
    HTTPD = httpd
    print("=" * 60)
    print(f"  Cherry Server Panel {VERSION} is running")
    for scheme in ("http", "https") if tls else ("http",):
        print(f"  On this PC:      {scheme}://localhost:{c['port']}")
        print(f"  On your network: {scheme}://{lan_ip()}:{c['port']}")
    if not c["pw_hash"]:
        print(f"\n  First run: open the panel and create your password.")
        print(f"  Setup code:  {SETUP_CODE}")
    if not psutil:
        print("\n  Tip: run 'pip install psutil' to see CPU and RAM usage.")
    print("=" * 60)
    signal.signal(signal.SIGTERM, lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        if RESTART_PANEL:
            SERVER.detach()
        elif SERVER.running():
            print("Stopping the Minecraft server (this can take a moment)...")
            SERVER.stop(wait=True)
    if RESTART_PANEL:
        httpd.server_close()
        sys.exit(RESTART_EXIT_CODE)


if __name__ == "__main__":
    if os.environ.pop("CHERRY_PANEL_CHILD", None):
        main()
    else:
        sys.exit(supervise())