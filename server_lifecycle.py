"""Server Lifecycle service extracted from the panel composition root."""
import collections
import re
import threading
from typing import TYPE_CHECKING

_OWN_EXPORTS = frozenset(('Server', 'acquire_server_lock', 'correlate_server_crashes', 'detect_version', 'incident_recovery_suggestions', 'incident_timeline_load', 'incident_timeline_path', 'kill_tree', 'monitor', 'next_time', 'record_incident', 'release_server_lock',))
__all__ = tuple(_OWN_EXPORTS)

if TYPE_CHECKING:
    from panel import *
    from panel import _logger

def bind_runtime(namespace, preserve=None):
    """Refresh dependencies supplied by panel.py while keeping this module's implementation symbols local."""
    globals().update({name: value for name, value in namespace.items()
                     if not name.startswith("__") and name != preserve})


# ---------------------------------------------------------------- server process
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
import hosted_process

RE_DONE = re.compile(r"Done \([\d.,]+s\)!")
RE_JOIN = re.compile(r"\]: (\S+) joined the game")
RE_LEAVE = re.compile(r"\]: (\S+) left the game")
RE_PLAYER_UUID = re.compile(r"UUID of player (\S+) is ([0-9a-fA-F-]{32,36})")
RE_VER = re.compile(r"Starting minecraft server version ([\w.\-+]+)")
INCIDENT_LIMIT = 500
_incident_lock = threading.RLock()


def incident_timeline_path():
    return os.path.join(queue_root(), "incident-timeline.json")


def incident_timeline_load():
    try:
        with open(incident_timeline_path(), encoding="utf-8") as stream:
            incidents = json.load(stream)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read incident timeline: {e}", 500)
    if not isinstance(incidents, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("time"), int) or
            not isinstance(item.get("type"), str) or not isinstance(item.get("message"), str) or
            not isinstance(item.get("details", {}), dict) for item in incidents):
        raise ApiError("Incident timeline has an invalid format", 500)
    return incidents[-INCIDENT_LIMIT:]


def record_incident(kind, message, details=None):
    if not isinstance(kind, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", kind):
        raise ApiError("Invalid incident type")
    if details is not None and not isinstance(details, dict):
        raise ApiError("Incident details must be an object")
    entry = {
        "id": uuid.uuid4().hex[:12],
        "type": kind,
        "message": str(message)[:300],
        "time": int(time.time()),
        "details": dict(details or {}),
    }
    with _incident_lock:
        incidents = incident_timeline_load()
        incidents.append(entry)
        atomic_write_json(incident_timeline_path(), incidents[-INCIDENT_LIMIT:])
    return entry


def correlate_server_crashes(window_seconds=600, now=None):
    if not isinstance(window_seconds, int) or window_seconds < 0:
        raise ApiError("Invalid crash correlation window")
    now = int(time.time() if now is None else now)
    crashes = [item for item in incident_timeline_load()
               if item.get("type") in ("server_crash", "startup_failure") and
               0 <= now - item["time"] <= window_seconds]
    signatures = collections.Counter(
        str(item.get("details", {}).get("error_signature") or "unknown") for item in crashes)
    signature, matches = signatures.most_common(1)[0] if signatures else ("", 0)
    return {
        "window_seconds": window_seconds,
        "count": len(crashes),
        "same_signature_count": matches,
        "error_signature": signature,
        "repeated": len(crashes) >= 2,
        "last_crash": crashes[-1]["time"] if crashes else None,
    }


def incident_recovery_suggestions():
    correlation = correlate_server_crashes()
    if not correlation["count"]:
        return []
    suggestions = ["Review the archived crash report and server log around the latest failure."]
    signature = correlation["error_signature"].lower()
    if "outofmemory" in signature or "out of memory" in signature:
        suggestions.append("Reduce memory-heavy plugins or world settings, then review the Java heap allocation.")
    if correlation["repeated"]:
        suggestions.append("Review the restart-on-crash setting and resolve the repeated error before restarting again.")
    return suggestions


def _crash_error_signature(lines):
    errors = [line for _, line in lines if re.search(
        r"\b(error|exception|failed|outofmemory|watchdog|fatal)\b", line, re.I)]
    if not errors:
        return "unknown"
    normalized = re.sub(r"\d+", "#", errors[-1].strip().lower())
    return re.sub(r"\s+", " ", normalized)[:180] or "unknown"


def acquire_server_lock(directory):
    path = os.path.join(directory, ".cherry-server.lock")
    handle = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError as e:
        handle.close()
        raise ApiError(f"Could not lock the server process file: {e}", 409)


def release_server_lock(handle):
    if not handle:
        return
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        handle.close()


class Server:
    def __init__(self):
        self.proc = None
        self.lock = threading.RLock()
        self.op = threading.Lock()
        self._stop_lock = threading.Lock()
        self._stop_thread = None
        self._process_lock_handle = None
        self.restart_active = False
        self.restart_progress = ""
        self.log = collections.deque(maxlen=4000)
        self.seq = 0
        self.state = "offline"
        self.started = None
        self.startup_diagnostic = ""
        self.players = set()
        self._player_uuids = {}
        self.mc_version = ""
        self.stop_requested = False
        self.crashes = []
        self.procs = {}
        self.stats = {}
        self.tps = None
        self.mspt = None
        self._io_last = None
        self._last_heap_sample = 0
        self._last_history_sample = 0
        self._metric_history = None

    def add(self, line):
        line = ANSI.sub("", str(line).rstrip("\r\n"))
        with self.lock:
            self.seq += 1
            self.log.append((self.seq, line))

    def lines_since(self, mark):
        with self.lock:
            return [(n, l) for n, l in self.log if n > mark]

    def console(self, since):
        with self.lock:
            if since > self.seq:
                since = 0
            return {"seq": self.seq, "lines": [l for n, l in self.log if n > since]}

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def load_tail(self):
        try:
            with open(os.path.join(server_dir(), "logs", "latest.log"), "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 20000))
                lines = f.read().decode("utf-8", "replace").splitlines()[-120:]
            if lines:
                for ln in lines:
                    self.add(ln)
                self.add("[panel] ---- end of previous log ----")
        except OSError:
            pass

    def start(self):
        if BACKUP_LOCK.locked() and not SNAPSHOT_READY.is_set():
            raise ApiError("Wait for the current backup or restore operation to finish before starting the server.", 409)
        with self.lock:
            if self.running():
                raise ApiError("The server is already running", 409)
            c = load_cfg()
            d = server_dir()
            os.makedirs(d, exist_ok=True)
            if not os.path.isfile(os.path.join(d, c["jar"])):
                raise ApiError(f"Server jar '{c['jar']}' was not found in the server folder. Install server software in Settings, or upload a jar in Files.")
            if not eula_ok():
                raise ApiError("eula", 412)
            lock_handle = acquire_server_lock(d)
            try:
                recover_startup_updates()
                apply_queue()
                cmd = build_cmd(c)
                p = hosted_process.launch(cmd, d, {"done": RE_DONE.pattern, "version": RE_VER.pattern,
                                                   "join": RE_JOIN.pattern, "leave": RE_LEAVE.pattern})
            except FileNotFoundError:
                release_server_lock(lock_handle)
                recover_startup_updates()
                raise ApiError(f"Java was not found ('{c['java_path']}'). Install Java, or set its full path in Settings.")
            except ApiError:
                release_server_lock(lock_handle)
                recover_startup_updates()
                raise
            except OSError as e:
                release_server_lock(lock_handle)
                recover_startup_updates()
                raise ApiError(f"Could not start the server process: {e}", 500)
            except Exception:
                release_server_lock(lock_handle)
                recover_startup_updates()
                raise
            self._process_lock_handle = lock_handle
            self.proc, self.state, self.started = p, "starting", time.time()
            self.startup_diagnostic = "Waiting for the server to report ready."
            self.restart_progress = "starting" if self.restart_active else ""
            self.players.clear()
            self.stop_requested = False
            self.procs, self.stats = {}, {}
            self._io_last = None
            self._last_heap_sample = 0
            self.tps = self.mspt = None
            self.add("[panel] Starting: " + " ".join(cmd))
            self._record_incident("server_starting", "Server startup started", {"jar": c["jar"]})
            threading.Thread(target=self._reader, args=(p,), daemon=True).start()

    def attach(self):
        """Reconnect to a server that kept running while the panel restarted."""
        d = server_dir()
        p = hosted_process.attach(d)
        if not p:
            return False
        with self.lock:
            try:
                self._process_lock_handle = acquire_server_lock(d)
            except ApiError as e:
                self.add(f"[panel] {e}")
            for line in p.history:  # shown only, so nothing is announced or recorded twice
                self.add(line)
            self.proc, self.started = p, p.started
            self.state = "online" if p.ready else "starting"
            self.players = set(p.players)
            self.mc_version = p.version
            self.startup_diagnostic = "Server reported ready." if p.ready else "Waiting for the server to report ready."
            self.add("[panel] Reconnected to the running server.")
            threading.Thread(target=self._reader, args=(p,), daemon=True).start()
        return True

    def detach(self):
        """Let go of the server without stopping it, before the panel restarts."""
        with self.lock:
            if self.running():
                self.proc.detached = True
                release_server_lock(self._process_lock_handle)
                self._process_lock_handle = None

    def start_safe(self):
        try:
            self.start()
        except ApiError as e:
            self.add("[panel] Could not start: " + str(e))
            self._record_incident("server_start_failed", "Server process could not start", {"error": str(e)[:180]})

    def _record_incident(self, kind, message, details=None):
        try:
            return record_incident(kind, message, details)
        except (ApiError, OSError) as e:
            self.add(f"[panel] Could not record incident timeline: {e}")
            return None

    def _reader(self, p):
        try:
            for line in p.stdout:
                self.add(line)
                self._read_performance(line)
                uuid_match = RE_PLAYER_UUID.search(line)
                if uuid_match:
                    self._player_uuids[uuid_match.group(1)] = uuid_match.group(2).lower()
                if self.state == "starting" and RE_DONE.search(line):
                    self.state = "online"
                    self.startup_diagnostic = "Server reported ready."
                    self._record_incident(
                        "server_started", "Server reported ready",
                        {"startup_seconds": max(0, int(time.time() - (self.started or time.time())))})
                    try:
                        clear_startup_transaction()
                    except ApiError as e:
                        self.add(f"[panel] Could not clear the completed update transaction: {e}")
                    notify("start", "🟢 Server is online")
                    cfg = load_cfg()
                    if cfg.get("maintenance_mode"):
                        try:
                            self.send("say [Maintenance] " + cfg["maintenance_message"])
                        except ApiError as e:
                            self.add(f"[panel] Could not announce maintenance mode: {e}")
                m = RE_VER.search(line)
                if m:
                    self.mc_version = m.group(1)
                m = RE_JOIN.search(line)
                if m:
                    self.players.add(m.group(1))
                    try:
                        record_player_join(m.group(1), self._player_uuids.pop(m.group(1), None))
                    except (ApiError, OSError) as e:
                        self.add(f"[panel] Could not update player profile: {e}")
                    notify("join", f"➡️ {m.group(1)} joined")
                m = RE_LEAVE.search(line)
                if m:
                    self.players.discard(m.group(1))
                    try:
                        record_player_leave(m.group(1))
                    except (ApiError, OSError) as e:
                        self.add(f"[panel] Could not update player profile: {e}")
                    notify("leave", f"⬅️ {m.group(1)} left")
        except Exception as e:
            self.add(f"[panel] Console reader error: {e}")
        code = p.wait()
        with self.lock:
            exited_during_startup = self.proc is p and self.state == "starting"
            started_at = self.started if self.proc is p else None
            if self.proc is p:
                departed_players = list(self.players)
                self.state, self.started = "offline", None
                self.players.clear()
                if not self.restart_active:
                    self.restart_progress = ""
                lock_handle, self._process_lock_handle = self._process_lock_handle, None
            else:
                departed_players = []
                lock_handle = None
            if exited_during_startup:
                self.startup_diagnostic = (
                    "Startup was stopped before the server reported ready." if self.stop_requested else
                    f"Server exited before reporting ready (exit code {code}). Check the console and crash reports.")
        for player in departed_players:
            try:
                record_player_leave(player)
            except (ApiError, OSError) as e:
                self.add(f"[panel] Could not close player session: {e}")
        release_server_lock(lock_handle)
        self.add(f"[panel] Server stopped (exit code {code})")
        if code != 0 and not self.stop_requested:
            signature = _crash_error_signature(self.lines_since(max(0, self.seq - 200)))
            incident_type = "startup_failure" if exited_during_startup else "server_crash"
            self._record_incident(incident_type, f"Server exited unexpectedly (exit code {code})", {
                "exit_code": code,
                "uptime_seconds": max(0, int(time.time() - started_at)) if started_at else 0,
                "error_signature": signature,
            })
            correlation = correlate_server_crashes()
            if correlation["repeated"]:
                self.add(f"[panel] Crash pattern repeated {correlation['same_signature_count']} time(s) in 10 minutes.")
        elif self.stop_requested:
            self._record_incident("server_stopped", "Server stopped by request", {"exit_code": code})
        if exited_during_startup:
            try:
                recover_startup_updates()
            except ApiError as e:
                self.add(f"[panel] Automatic update rollback failed: {e}")
                self.startup_diagnostic = f"Automatic update rollback failed: {e}"
        if code != 0 and not self.stop_requested:
            notify("crash", f"💥 Server crashed (exit code {code})")
            self.collect_crash_report()
        elif not self.restart_active:
            notify("stop", "🔴 Server stopped")
        if self.proc is p and not self.stop_requested and code != 0 and load_cfg()["restart_on_crash"]:
            now = time.time()
            self.crashes = [t for t in self.crashes if now - t < 600] + [now]
            if len(self.crashes) > 3:
                self.add("[panel] The server crashed 4 times in 10 minutes. Auto-restart is paused; check the log and start it manually.")
            else:
                self.add("[panel] The server crashed. Restarting in 8 seconds...")
                threading.Timer(8, self.start_safe).start()

    def _read_performance(self, line):
        updated = False
        tps = re.search(r"TPS from last 1m, 5m, 15m:\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)", line, re.I)
        if tps:
            self.tps = [float(v) for v in tps.groups()]
            updated = True
        mspt = re.search(r"Tick durations .*?:\s*([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)(?:\s*ms)?", line, re.I)
        if mspt:
            self.mspt = float(mspt.group(2))
            updated = True
        if updated:
            self._notify_performance_warning()

    def _notify_performance_warning(self):
        c = load_cfg()
        try:
            tps_limit = float(c.get("discord_performance_tps_threshold", 18))
            mspt_limit = float(c.get("discord_performance_mspt_threshold", 50))
            cooldown = max(60, int(c.get("discord_performance_cooldown", 900)))
        except (TypeError, ValueError, OverflowError) as e:
            self.add(f"[panel] Invalid Discord performance warning settings: {e}")
            return
        issues = []
        if self.tps and self.tps[0] < tps_limit:
            issues.append(f"TPS is {self.tps[0]:.1f} (threshold {tps_limit:g})")
        if self.mspt is not None and self.mspt > mspt_limit:
            issues.append(f"MSPT is {self.mspt:.1f} (threshold {mspt_limit:g})")
        signature = "; ".join(issues)
        if not signature:
            self._perf_warning_signature = ""
            return
        now = time.time()
        previous = getattr(self, "_perf_warning_signature", "")
        last = getattr(self, "_perf_warning_last", 0)
        if signature != previous or now - last >= cooldown:
            self._perf_warning_signature = signature
            self._perf_warning_last = now
            notify("performance_warning", "⚠️ Server performance warning: " + signature)

    def collect_crash_report(self):
        directory = server_dir()
        crash_dir = os.path.join(directory, "crash-reports")
        try:
            candidates = []
            latest = os.path.join(directory, "logs", "latest.log")
            if os.path.isfile(latest):
                candidates.append(latest)
            if os.path.isdir(crash_dir):
                reports = [os.path.join(crash_dir, n) for n in os.listdir(crash_dir)
                           if n.lower().endswith((".txt", ".log"))]
                candidates.extend(sorted(reports, key=os.path.getmtime, reverse=True)[:5])
            os.makedirs(crash_dir, exist_ok=True)
            target = os.path.join(crash_dir, "panel-crash-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + ".zip")
            with zipfile.ZipFile(target + ".part", "w", zipfile.ZIP_DEFLATED) as archive:
                for path in dict.fromkeys(candidates):
                    archive.write(path, os.path.relpath(path, directory))
                if not candidates:
                    archive.writestr("console.txt", "\n".join(line for _, line in self.lines_since(0)))
            os.replace(target + ".part", target)
            self.add("[panel] Crash diagnostics saved: " + os.path.basename(target))
        except OSError as e:
            self.add(f"[panel] Could not collect crash diagnostics: {e}")

    def _heap_stats(self, root, cfg):
        now = time.time()
        if now - self._last_heap_sample < 30:
            return
        self._last_heap_sample = now
        self.stats.pop("heap_used", None)
        self.stats.pop("heap_committed", None)
        java_path = cfg.get("java_path") or "java"
        java_dir = os.path.dirname(os.path.abspath(java_path)) if os.path.dirname(java_path) else ""
        jcmd = os.path.join(java_dir, "jcmd.exe" if os.name == "nt" else "jcmd") if java_dir else shutil.which("jcmd")
        if not jcmd or not os.path.isfile(jcmd):
            return
        try:
            java_proc = next((proc for proc in [root] + root.children(recursive=True)
                              if "java" in proc.name().lower()), root)
            result = subprocess.run([jcmd, str(java_proc.pid), "GC.heap_info"],
                                    capture_output=True, text=True, timeout=4,
                                    creationflags=0x08000000 if os.name == "nt" else 0)
            used = re.search(r"\bused\s+(\d+)K", result.stdout, re.I)
            total = re.search(r"\btotal\s+(\d+)K", result.stdout, re.I)
            if result.returncode == 0 and used:
                self.stats["heap_used"] = int(used.group(1)) // 1024
                if total:
                    self.stats["heap_committed"] = int(total.group(1)) // 1024
        except (OSError, subprocess.TimeoutExpired, psutil.Error):
            return

    def metrics_history(self):
        if self._metric_history is None:
            path = os.path.join(server_dir(), "update-queue", "server-metrics.json")
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, list):
                    raise ValueError("Server metrics history must be a list")
                self._metric_history = data[-1440:]
            except FileNotFoundError:
                self._metric_history = []
        return list(self._metric_history)

    def record_metrics(self):
        now = time.time()
        if now - self._last_history_sample < 60:
            return
        self._last_history_sample = now
        sample = {"time": int(now), "state": self.state if self.running() else "offline",
                  "cpu": self.stats.get("cpu"), "ram": self.stats.get("ram"),
                  "heap": self.stats.get("heap_used"), "tps": self.tps,
                  "mspt": self.mspt, "net_in": self.stats.get("net_in"),
                  "net_out": self.stats.get("net_out")}
        history = self.metrics_history()
        history.append(sample)
        history = history[-1440:]
        path = os.path.join(server_dir(), "update-queue", "server-metrics.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write_json(path, history)
        self._metric_history = history

    def send(self, cmd, echo=True):
        with self.lock:
            if not self.running():
                raise ApiError("The server is not running", 409)
            try:
                self.proc.stdin.write(cmd + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                raise ApiError("Could not write to the server process", 500)
            if echo:
                self.add("> " + cmd)

    def stop(self, wait=False):
        with self._stop_lock:
            if not self.running():
                return
            p = self.proc
            if self.state == "stopping":
                t = self._stop_thread
            else:
                self.stop_requested, self.state = True, "stopping"
                self.add("[panel] Stopping server...")
                try:
                    self.send("stop", echo=False)
                except ApiError:
                    pass

                def killer():
                    try:
                        p.wait(load_cfg()["stop_timeout"])
                    except subprocess.TimeoutExpired:
                        self.add("[panel] The server did not stop in time. Killing the process.")
                        if p.poll() is None:
                            self.stop_requested = True
                            try:
                                kill_tree(p)
                            except OSError as e:
                                self.add(f"[panel] Force-stop failed: {e}")
                            try:
                                p.wait(10)
                            except subprocess.TimeoutExpired:
                                self.add("[panel] The server process is still running after force-stop.")
                t = threading.Thread(target=killer, daemon=True)
                self._stop_thread = t
                t.start()
        if wait:
            if t:
                t.join()
            if p.poll() is None:
                raise ApiError("The server process did not stop after the graceful and forced shutdown timeouts.", 500)

    def kill(self):
        if self.running():
            self.stop_requested = True
            self.add("[panel] Killing the server process")
            kill_tree(self.proc)

    def restart(self):
        if not self.op.acquire(blocking=False):
            raise ApiError("A restart is already in progress", 409)
        self.restart_active = True
        self.restart_progress = "stopping" if self.running() else "starting"

        def work():
            try:
                # Stay online until a backup has finished reading the live files.
                while BACKUP_LOCK.locked() and not SNAPSHOT_READY.is_set():
                    self.restart_progress = "waiting for backup"
                    time.sleep(1)
                if self.running():
                    self.restart_progress = "stopping"
                    self.add("[panel] Restarting server...")
                    self.stop(wait=True)
                if self.running():
                    raise ApiError("The server is still running; restart was cancelled to prevent a second process.", 409)
                lock_deadline = time.time() + 10
                while time.time() < lock_deadline:
                    with self.lock:
                        if self._process_lock_handle is None:
                            break
                    time.sleep(0.1)
                with self.lock:
                    if self._process_lock_handle is not None:
                        raise ApiError("The stopped server still holds its process lock; restart was cancelled.", 500)
                time.sleep(1)
                self.restart_progress = "starting"
                self.start()
                deadline = time.time() + 180
                while time.time() < deadline and self.running() and self.state == "starting":
                    time.sleep(0.25)
                if self.state != "online":
                    if self.running():
                        self.add("[panel] Server startup verification timed out; stopping the unverified process.")
                        self.stop(wait=True)
                    raise ApiError("The restarted server did not report that it finished starting.")
                self.restart_progress = "complete"
                self.add("[panel] Restart complete; server startup verified.")
                notify("restart", "🔄 Server restart completed and startup was verified")
            except Exception as e:
                self.restart_progress = "failed"
                self.add(f"[panel] Restart failed: {e}")
            finally:
                self.restart_active = False
                self.op.release()
        try:
            threading.Thread(target=work, daemon=True).start()
        except RuntimeError as e:
            self.restart_active = False
            self.restart_progress = "failed"
            self.op.release()
            raise ApiError(f"Could not start the restart task: {e}", 500)

    def sample(self):
        """CPU and memory of the server: the launched process plus everything it started.
        On Windows 'java' is often a small launcher that runs the real Java as a child."""
        p = self.proc
        if not psutil or not self.running():
            self.procs, self.stats = {}, {}
            self._io_last = None
            self.record_metrics()
            return
        try:
            root = psutil.Process(p.pid)
            tree = [root] + root.children(recursive=True)
        except psutil.Error:
            return
        seen, cpu, ram, measured = {}, 0.0, 0, False
        try:
            network = psutil.net_io_counters()
        except psutil.Error:
            network = None
        io_read = network.bytes_recv if network else None
        io_write = network.bytes_sent if network else None
        for proc in tree:
            old = self.procs.get(proc.pid)
            # Process equality includes the start time, so a reused pid is not mistaken for the old one
            keep = old if old == proc else proc
            try:
                value = keep.cpu_percent(None)  # the first call only sets the baseline
                ram += keep.memory_info().rss
            except psutil.Error:
                continue
            if keep is old:
                cpu += value
                measured = True
            seen[proc.pid] = keep
        self.procs = seen
        stats = {"ram": ram // 1048576, "net_in": None, "net_out": None}
        now = time.time()
        if self._io_last and io_read is not None:
            previous_time, previous_read, previous_write = self._io_last
            elapsed = max(now - previous_time, 0.001)
            stats["net_in"] = round(max(0, io_read - previous_read) / elapsed / 1024, 1)
            stats["net_out"] = round(max(0, io_write - previous_write) / elapsed / 1024, 1)
        self._io_last = (now, io_read, io_write) if io_read is not None else None
        if measured:
            stats["cpu"] = round(min(100.0, cpu / (psutil.cpu_count() or 1)), 1)
        if self.proc is p:
            self.stats.update(stats)
            self._heap_stats(root, load_cfg())
            self.record_metrics()

    def info(self):
        c = load_cfg()
        run = self.running()
        d = {"state": self.state if run else "offline",
             "restart_progress": self.restart_progress,
             "uptime": int(time.time() - self.started) if (run and self.started) else 0,
             "startup_diagnostic": self.startup_diagnostic,
             "players": sorted(self.players), "mc_version": self.mc_version or detect_version(),
             "tps": self.tps, "mspt": self.mspt,
             "maintenance_mode": bool(c.get("maintenance_mode")),
             "maintenance_message": c.get("maintenance_message", DEFAULTS["maintenance_message"]),
             "max_players": prop("max-players", "20"), "server_port": prop("server-port", "25565"),
             "jar_ok": os.path.isfile(os.path.join(server_dir(), c["jar"])), "eula_ok": eula_ok(),
             "has_psutil": psutil is not None, "host_name": socket.gethostname(),
             "queue_mode": bool(c["queue_mode"]), "queued": len(queue_load())}
        if psutil:
            try:
                vm = psutil.virtual_memory()
                d["sys_ram"], d["sys_ram_used"] = vm.total // 1048576, (vm.total - vm.available) // 1048576
                if run:
                    d.update(self.stats)
                    memory = re.fullmatch(r"(\d+)([MG])", str(c.get("xmx", "")), re.I)
                    if memory:
                        d["heap_limit"] = int(memory.group(1)) * (1024 if memory.group(2).upper() == "G" else 1)
            except Exception:
                pass
        try:
            du = shutil.disk_usage(server_dir())
            d["disk_free"], d["disk_total"] = du.free // 1048576, du.total // 1048576
        except OSError:
            pass
        nxt = next_time(c["restart_times"])
        d["next_restart_in"] = int((nxt - datetime.datetime.now()).total_seconds()) if nxt else None
        d["next_restart_at"] = nxt.strftime("%H:%M") if nxt else None
        d["restart_times"] = c["restart_times"]
        d["backup_running"] = BACKUP_LOCK.locked()
        bl = list_backups()
        d["last_backup"] = bl[0]["mtime"] if bl else None
        d["plugin_update_available"] = int(c.get("plugin_update_available", 0) or 0)
        d["plugin_update_error"] = str(c.get("plugin_update_error", ""))[:200]
        thresholds = c.get("dashboard_thresholds", DEFAULTS["dashboard_thresholds"])
        warnings = []
        if run and self.tps and self.tps[0] < thresholds.get("tps", 18):
            warnings.append({"code": "tps", "message": f"TPS is low ({self.tps[0]:.1f})"})
        if run and self.mspt is not None and self.mspt > thresholds.get("mspt", 50):
            warnings.append({"code": "mspt", "message": f"MSPT is high ({self.mspt:.1f} ms)"})
        if d.get("cpu") is not None and d["cpu"] >= thresholds.get("cpu", 90):
            warnings.append({"code": "cpu", "message": f"CPU usage is high ({d['cpu']}%)"})
        if d.get("sys_ram") and d.get("sys_ram_used") is not None:
            ram_percent = d["sys_ram_used"] / d["sys_ram"] * 100
            if ram_percent >= thresholds.get("ram", 90):
                warnings.append({"code": "ram", "message": f"Host memory usage is high ({ram_percent:.0f}%)"})
        if d.get("disk_total") and d.get("disk_free") is not None:
            disk_percent = d["disk_free"] / d["disk_total"] * 100
            if disk_percent <= thresholds.get("disk", 10):
                warnings.append({"code": "disk", "message": f"Disk space is low ({disk_percent:.0f}% free)"})
        d["health_warnings"] = warnings
        d["jobs"] = list(JOBS.values())[-10:]
        return d


SERVER = Server()


def detect_version():
    try:
        with open(os.path.join(server_dir(), "version_history.json"), encoding="utf-8") as f:
            m = re.search(r"\(MC: ([^)]+)\)", json.load(f).get("currentVersion", ""))
            return m.group(1) if m else ""
    except Exception:
        return ""


def next_time(times):
    now = datetime.datetime.now()
    out = []
    for t in times:
        h, m = map(int, t.split(":"))
        d = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if d <= now:
            d += datetime.timedelta(days=1)
        out.append(d)
    return min(out) if out else None


def kill_tree(p):
    if psutil:
        try:
            for child in psutil.Process(p.pid).children(recursive=True):
                try:
                    child.kill()
                except psutil.Error:
                    pass
        except psutil.Error:
            pass
    elif os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    p.kill()


def monitor():
    while True:
        try:
            SERVER.sample()
        except Exception:
            _logger.exception("server_monitor_failed")
        time.sleep(2)


