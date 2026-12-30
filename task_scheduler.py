"""Task Scheduler service extracted from the panel composition root."""
import threading
from typing import TYPE_CHECKING

_OWN_EXPORTS = frozenset(('execute_panel_task', 'finish_scheduled_task', 'launch_auto_plugin_check', 'launch_scheduled_task', 'restart_sequence', 'run_scheduled_tasks', 'scheduler', 'task_next_window', 'task_rule_matches', 'task_store_load', 'task_store_save',))
__all__ = tuple(_OWN_EXPORTS)

if TYPE_CHECKING:
    from panel import *
    from panel import _cfg_lock, _logger

def bind_runtime(namespace, preserve=None):
    """Refresh dependencies supplied by panel.py while keeping this module's implementation symbols local."""
    globals().update({name: value for name, value in namespace.items()
                     if not name.startswith("__") and name != preserve})


# ---------------------------------------------------------------- scheduler
_AUTO_UPDATE_LOCK = threading.Lock()
TASKS_PATH = ""
_task_lock = threading.RLock()
_scheduled_running = set()


def task_store_load():
    try:
        with open(TASKS_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"tasks": [], "history": []}
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read scheduled tasks: {e}", 500)
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list) or not isinstance(data.get("history"), list):
        raise ApiError("Scheduled task data has an invalid format", 500)
    return data


def task_store_save(data):
    atomic_write_json(TASKS_PATH, data)


def task_next_window(task, now):
    start, end = task.get("window_start", ""), task.get("window_end", "")
    if not start and not end:
        return None
    if not valid_hhmm(start) or not valid_hhmm(end):
        raise ApiError("The task maintenance window is invalid", 500)
    sh, sm = map(int, start.split(":"))
    eh, em = map(int, end.split(":"))
    current = now.time()
    start_time, end_time = datetime.time(sh, sm), datetime.time(eh, em)
    if start_time < end_time:
        if start_time <= current < end_time:
            return None
        day = now.date() if current < start_time else now.date() + datetime.timedelta(days=1)
    else:
        if current >= start_time or current < end_time:
            return None
        day = now.date()
    return datetime.datetime.combine(day, start_time)


def task_rule_matches(task):
    rule = task.get("rule", "always")
    if rule == "server_online":
        return SERVER.running()
    if rule == "server_offline":
        return not SERVER.running()
    if rule == "maintenance":
        return bool(load_cfg().get("maintenance_mode"))
    return rule == "always"


def execute_panel_task(task, job):
    kind = task["type"]
    if kind == "command":
        if not SERVER.running():
            raise ApiError("The server is not running", 409)
        SERVER.send(task["command"])
        return "Scheduled command sent"
    if kind == "restart":
        if not SERVER.running():
            raise ApiError("The server is not running", 409)
        SERVER.restart()
        deadline = time.time() + int(load_cfg().get("stop_timeout", 90)) + 200
        while SERVER.restart_active and (time.time() < deadline or BACKUP_LOCK.locked()):
            job["message"] = "Server restart: " + (SERVER.restart_progress or "in progress")
            job["progress"] = 0.25 if SERVER.restart_progress == "stopping" else 0.65
            time.sleep(0.25)
        if SERVER.restart_active:
            raise ApiError("The server restart task did not finish in time", 504)
        if SERVER.restart_progress != "complete":
            raise ApiError("The server restart failed; check the server console")
        return "Server restart started"
    if kind == "backup":
        return make_backup("task", job, task["backup_type"])
    if kind == "plugin_check":
        if not _AUTO_UPDATE_LOCK.acquire(blocking=False):
            raise ApiError("A plugin update check is already running", 409)
        return auto_plugin_check(job, load_cfg())
    if kind == "log_cleanup":
        log_dir = os.path.join(server_dir(), "logs")
        cutoff = time.time() - task["retention_days"] * 86400
        removed = 0
        if os.path.isdir(log_dir):
            for name in os.listdir(log_dir):
                path = os.path.join(log_dir, name)
                if name.lower() == "latest.log" or not name.lower().endswith((".log", ".gz", ".txt")):
                    continue
                if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                    os.remove(path)
                    removed += 1
        return f"Removed {removed} old log file{'s' if removed != 1 else ''}"
    if kind == "discord":
        discord_send(task["message"])
        return "Discord announcement sent"
    raise ApiError("Unknown scheduled task type", 500)


def finish_scheduled_task(task, manual, job):
    now = int(time.time())
    error = job["state"] != "done"
    status = "failed" if error else "completed"
    message = str(job.get("message", ""))[:1000]
    should_notify = False
    try:
        with _task_lock:
            data = task_store_load()
            current = next((item for item in data["tasks"] if item.get("id") == task["id"]), None)
            if current and not manual:
                if error:
                    attempts = int(current.get("retry_count", 0))
                    if attempts < int(current.get("retries", 0)):
                        current["retry_count"] = attempts + 1
                        current["next_run"] = now + int(current.get("retry_delay", 5)) * 60
                        status = "retrying"
                    else:
                        current["retry_count"] = 0
                        current["next_run"] = now + int(current["interval_minutes"]) * 60
                        should_notify = True
                else:
                    current["retry_count"] = 0
                    current["next_run"] = now + int(current["interval_minutes"]) * 60
            elif error and manual:
                should_notify = True
            data["history"].append({
                "id": uuid.uuid4().hex[:12], "task_id": task["id"], "task_name": task["name"],
                "status": status, "started": int(job.get("started", now)), "finished": now,
                "duration": max(0, now - int(job.get("started", now))), "message": message,
            })
            data["history"] = data["history"][-500:]
            task_store_save(data)
    finally:
        with _task_lock:
            _scheduled_running.discard(task["id"])
    if should_notify:
        notify("task_failure", f"Scheduled task '{task['name']}' failed: {message}")


def launch_scheduled_task(task, manual=False):
    try:
        with _task_lock:
            if task["id"] in _scheduled_running:
                return False
            _scheduled_running.add(task["id"])
            if not manual:
                data = task_store_load()
                current = next((item for item in data["tasks"] if item.get("id") == task["id"]), None)
                if current:
                    current["last_run"] = int(time.time())
                    if not int(current.get("retry_count", 0)):
                        current["next_run"] = int(time.time()) + int(current["interval_minutes"]) * 60
                    task = dict(current)
                    task_store_save(data)
        run_job(task["name"], lambda job: execute_panel_task(task, job),
                lambda job: finish_scheduled_task(task, manual, job))
    except Exception:
        with _task_lock:
            _scheduled_running.discard(task["id"])
        raise
    return True


def run_scheduled_tasks(now=None):
    current_time = now or datetime.datetime.now()
    timestamp = int(current_time.timestamp())
    with _task_lock:
        tasks = [dict(task) for task in task_store_load()["tasks"]]
    for task in tasks:
        if not task.get("enabled") or int(task.get("next_run", 0)) > timestamp:
            continue
        if task.get("id") in _scheduled_running:
            continue
        next_window = task_next_window(task, current_time)
        if next_window:
            with _task_lock:
                data = task_store_load()
                live = next((item for item in data["tasks"] if item.get("id") == task["id"]), None)
                if live:
                    live["next_run"] = int(next_window.timestamp())
                    task_store_save(data)
            continue
        if not task_rule_matches(task):
            with _task_lock:
                data = task_store_load()
                live = next((item for item in data["tasks"] if item.get("id") == task["id"]), None)
                if live:
                    live["next_run"] = timestamp + 60
                    task_store_save(data)
            continue
        launch_scheduled_task(task)


def launch_auto_plugin_check(settings):
    if not _AUTO_UPDATE_LOCK.acquire(blocking=False):
        return False
    scheduled = False
    try:
        with _cfg_lock:
            fresh = load_cfg()
            fresh["plugin_update_last_check"] = int(time.time())
            save_cfg(fresh)
        run_job("Automatic plugin update check",
                lambda job, current_settings=dict(settings): auto_plugin_check(job, current_settings))
        scheduled = True
        return True
    finally:
        if not scheduled:
            _AUTO_UPDATE_LOCK.release()


def restart_sequence(target, c):
    if not SERVER.running():
        return
    if c["restart_warn"]:
        for off, txt in ((300, "5 minutes"), (60, "1 minute"), (30, "30 seconds"), (10, "10 seconds"), (5, "5 seconds")):
            wait = (target - datetime.datetime.now()).total_seconds() - off
            if wait < -1:
                continue
            time.sleep(max(wait, 0))
            try:
                SERVER.send(f"say Server restarting in {txt}")
            except ApiError:
                return
    time.sleep(max((target - datetime.datetime.now()).total_seconds(), 0))
    if not SERVER.running():
        return
    SERVER.add("[panel] Scheduled daily restart")
    if c["backup_before_restart"]:
        try:
            make_backup("restart")
        except Exception as e:
            SERVER.add(f"[panel] Backup before restart failed: {e}")
    try:
        SERVER.restart()
    except ApiError as e:
        SERVER.add(f"[panel] Scheduled restart was skipped: {e}")


def scheduler():
    done = set()
    last_plugin_interval = None
    while True:
        time.sleep(5)
        try:
            c = load_cfg()
            now = datetime.datetime.now()
            run_scheduled_tasks(now)
            expire_player_punishments()
            schedule_discord_dispatch()
            interval = int(c.get("plugin_update_interval", 60)) * 60
            if c.get("plugin_auto_check", True) and interval != last_plugin_interval:
                last_plugin_interval = interval
                if not c.get("plugin_update_last_check"):
                    with _cfg_lock:
                        fresh = load_cfg()
                        if not fresh.get("plugin_update_last_check"):
                            fresh["plugin_update_last_check"] = int(time.time())
                            save_cfg(fresh)
                    c = load_cfg()
            if c.get("plugin_auto_check", True) and time.time() - int(c.get("plugin_update_last_check", 0)) >= interval:
                launch_auto_plugin_check(c)
            warn = 300 if c["restart_warn"] else 0
            for t in c["restart_times"]:
                h, m = map(int, t.split(":"))
                target = now.replace(hour=h, minute=m, second=0, microsecond=0)
                delta = (target - now).total_seconds()
                key = ("r", c.get("active_server_profile", "default"), target.isoformat())
                if key not in done and -30 <= delta <= warn:
                    done.add(key)
                    threading.Thread(target=restart_sequence, args=(target, c), daemon=True).start()
            if c["backup_enabled"] and valid_hhmm(c["backup_time"]):
                h, m = map(int, c["backup_time"].split(":"))
                target = now.replace(hour=h, minute=m, second=0, microsecond=0)
                key = ("b", c.get("active_server_profile", "default"), target.isoformat())
                if key not in done and 0 <= (now - target).total_seconds() <= 60:
                    done.add(key)

                    def go(backup_type=c.get("backup_type", "full")):
                        try:
                            make_backup("auto", backup_type=backup_type)
                        except Exception as e:
                            _logger.exception("scheduled_backup_failed")
                            SERVER.add(f"[panel] Scheduled backup failed: {e}")
                    threading.Thread(target=go, daemon=True).start()
            if len(done) > 60:
                done.clear()
        except Exception:
            _logger.exception("scheduler_failed")


