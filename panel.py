#!/usr/bin/env python3
"""Cherry Server Panel - a self-hosted Minecraft server panel.
Python 3.9+. No third-party packages required (psutil is optional, for CPU/RAM stats)."""
import os, sys, re, json, time, shutil, secrets, hashlib, hmac, threading, subprocess, zipfile
import tempfile, collections, datetime, socket, signal, traceback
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
STATIC = os.path.join(BASE, "static")
BACKUP_DIR = os.path.join(BASE, "backups")
UA = "cherry-server-panel/2.0 (self-hosted)"
MR = "https://api.modrinth.com/v2"

DEFAULTS = dict(
    host="0.0.0.0", port=8080,
    server_dir="server", jar="server.jar",
    java_path="java", xms="2G", xmx="4G", jvm_args="", server_args="nogui",
    auto_start=False, restart_on_crash=True, stop_timeout=90,
    restart_times=["05:00"], restart_warn=True,
    backup_enabled=False, backup_time="04:30", backup_keep=7, backup_before_restart=False,
    queue_mode=False, users={},
    discord_webhook="", discord_token="", discord_channel="", discord_events=["start", "stop", "crash", "backup"],
    pw_salt="", pw_hash="",
)


class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------- config
_cfg_lock = threading.RLock()


def load_cfg():
    with _cfg_lock:
        c = dict(DEFAULTS)
        try:
            with open(CFG_PATH, encoding="utf-8") as f:
                c.update(json.load(f))
        except FileNotFoundError:
            pass
        except Exception as e:
            print("Could not read panel_config.json:", e)
        return c


def save_cfg(c):
    with _cfg_lock:
        tmp = CFG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(c, f, indent=2)
        os.replace(tmp, CFG_PATH)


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


def run_job(title, fn):
    global _job_n
    with _jobs_lock:
        _job_n += 1
        j = {"id": _job_n, "title": title, "state": "running", "progress": 0.0, "message": ""}
        JOBS[_job_n] = j
        while len(JOBS) > 30:
            JOBS.popitem(last=False)

    def work():
        try:
            j["message"] = fn(j) or "Done"
            j["progress"] = 1
            j["state"] = "done"
        except ApiError as e:
            j["message"], j["state"] = str(e), "error"
        except Exception as e:
            traceback.print_exc()
            j["message"], j["state"] = f"{type(e).__name__}: {e}", "error"

    threading.Thread(target=work, daemon=True).start()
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
        if os.path.normcase(dp) == os.path.normcase(root) and skip:
            dn[:] = [x for x in dn if x not in skip]
        for f in fn:
            yield os.path.join(dp, f)


def safe_extract(zpath, dest, job=None):
    dest = os.path.realpath(dest)
    with zipfile.ZipFile(zpath) as z:
        infos = z.infolist()
        for i, m in enumerate(infos):
            tp = os.path.realpath(os.path.join(dest, m.filename))
            if os.path.normcase(tp) != os.path.normcase(dest) and not os.path.normcase(tp).startswith(os.path.normcase(dest) + os.sep):
                raise ApiError("The zip contains unsafe paths")
            if m.is_dir():
                os.makedirs(tp, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(tp), exist_ok=True)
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


# ---------------------------------------------------------------- discord
EVENTS = ("start", "stop", "crash", "join", "leave", "backup")


def discord_send(text):
    c = load_cfg()
    headers = {"User-Agent": "DiscordBot (cherry-server-panel, 2.1)", "Content-Type": "application/json"}
    if c["discord_webhook"]:
        url = c["discord_webhook"]
    elif c["discord_token"] and c["discord_channel"]:
        url = f"https://discord.com/api/v10/channels/{c['discord_channel']}/messages"
        headers["Authorization"] = "Bot " + c["discord_token"]
    else:
        raise ApiError("Add a webhook URL, or a bot token and channel ID, then save")
    body = json.dumps({"content": text[:1900], "allowed_mentions": {"parse": []}}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=10).close()
    except (OSError, ValueError) as e:
        raise ApiError(f"Discord refused the message: {e}", 502)


def notify(event, text):
    if event not in load_cfg()["discord_events"]:
        return

    def work():
        try:
            discord_send(text)
        except ApiError as e:
            if "Add a webhook" not in str(e):
                SERVER.add(f"[panel] {e}")
    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- server process
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
RE_DONE = re.compile(r"Done \([\d.,]+s\)!")
RE_JOIN = re.compile(r"\]: (\S+) joined the game")
RE_LEAVE = re.compile(r"\]: (\S+) left the game")
RE_VER = re.compile(r"Starting minecraft server version ([\w.\-+]+)")


class Server:
    def __init__(self):
        self.proc = None
        self.lock = threading.RLock()
        self.op = threading.Lock()
        self.log = collections.deque(maxlen=4000)
        self.seq = 0
        self.state = "offline"
        self.started = None
        self.players = set()
        self.mc_version = ""
        self.stop_requested = False
        self.crashes = []
        self.procs = {}
        self.stats = {}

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
            apply_queue()
            cmd = build_cmd(c)
            kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
            try:
                p = subprocess.Popen(cmd, cwd=d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace", bufsize=1, **kw)
            except FileNotFoundError:
                raise ApiError(f"Java was not found ('{c['java_path']}'). Install Java, or set its full path in Settings.")
            self.proc, self.state, self.started = p, "starting", time.time()
            self.players.clear()
            self.stop_requested = False
            self.procs, self.stats = {}, {}
            self.add("[panel] Starting: " + " ".join(cmd))
            threading.Thread(target=self._reader, args=(p,), daemon=True).start()

    def start_safe(self):
        try:
            self.start()
        except ApiError as e:
            self.add("[panel] Could not start: " + str(e))

    def _reader(self, p):
        try:
            for line in p.stdout:
                self.add(line)
                if self.state == "starting" and RE_DONE.search(line):
                    self.state = "online"
                    notify("start", "🟢 Server is online")
                m = RE_VER.search(line)
                if m:
                    self.mc_version = m.group(1)
                m = RE_JOIN.search(line)
                if m:
                    self.players.add(m.group(1))
                    notify("join", f"➡️ {m.group(1)} joined")
                m = RE_LEAVE.search(line)
                if m:
                    self.players.discard(m.group(1))
                    notify("leave", f"⬅️ {m.group(1)} left")
        except Exception as e:
            self.add(f"[panel] Console reader error: {e}")
        code = p.wait()
        with self.lock:
            if self.proc is p:
                self.state, self.started = "offline", None
                self.players.clear()
        self.add(f"[panel] Server stopped (exit code {code})")
        if code != 0 and not self.stop_requested:
            notify("crash", f"💥 Server crashed (exit code {code})")
        else:
            notify("stop", "🔴 Server stopped")
        if self.proc is p and not self.stop_requested and code != 0 and load_cfg()["restart_on_crash"]:
            now = time.time()
            self.crashes = [t for t in self.crashes if now - t < 600] + [now]
            if len(self.crashes) > 3:
                self.add("[panel] The server crashed 4 times in 10 minutes. Auto-restart is paused; check the log and start it manually.")
            else:
                self.add("[panel] The server crashed. Restarting in 8 seconds...")
                threading.Timer(8, self.start_safe).start()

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
        if not self.running():
            return
        self.stop_requested, self.state = True, "stopping"
        self.add("[panel] Stopping server...")
        p = self.proc
        try:
            self.send("stop", echo=False)
        except ApiError:
            pass

        def killer():
            try:
                p.wait(load_cfg()["stop_timeout"])
            except subprocess.TimeoutExpired:
                self.add("[panel] The server did not stop in time. Killing the process.")
                self.kill()
        t = threading.Thread(target=killer, daemon=True)
        t.start()
        if wait:
            t.join()

    def kill(self):
        if self.running():
            self.stop_requested = True
            self.add("[panel] Killing the server process")
            kill_tree(self.proc)

    def restart(self):
        def work():
            with self.op:
                if self.running():
                    self.stop(wait=True)
                    t = time.time()
                    while self.running() and time.time() - t < 30:
                        time.sleep(0.3)
                time.sleep(1.5)
                self.start_safe()
        threading.Thread(target=work, daemon=True).start()

    def sample(self):
        """CPU and memory of the server: the launched process plus everything it started.
        On Windows 'java' is often a small launcher that runs the real Java as a child."""
        p = self.proc
        if not psutil or not self.running():
            self.procs, self.stats = {}, {}
            return
        try:
            root = psutil.Process(p.pid)
            tree = [root] + root.children(recursive=True)
        except psutil.Error:
            return
        seen, cpu, ram, measured = {}, 0.0, 0, False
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
        stats = {"ram": ram // 1048576}
        if measured:
            stats["cpu"] = round(min(100.0, cpu / (psutil.cpu_count() or 1)), 1)
        if self.proc is p:
            self.stats = stats

    def info(self):
        c = load_cfg()
        run = self.running()
        d = {"state": self.state if run else "offline",
             "uptime": int(time.time() - self.started) if (run and self.started) else 0,
             "players": sorted(self.players), "mc_version": self.mc_version or detect_version(),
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
            traceback.print_exc()
        time.sleep(2)


# ---------------------------------------------------------------- backups
BACKUP_LOCK = threading.Lock()


def list_backups():
    out = []
    try:
        for n in os.listdir(BACKUP_DIR):
            if n.endswith(".zip"):
                st = os.stat(os.path.join(BACKUP_DIR, n))
                out.append({"name": n, "size": st.st_size, "mtime": int(st.st_mtime)})
    except OSError:
        pass
    return sorted(out, key=lambda x: -x["mtime"])


def make_backup(label="manual", job=None):
    if not BACKUP_LOCK.acquire(blocking=False):
        raise ApiError("A backup is already running", 409)
    frozen = False
    try:
        d = server_dir()
        if not os.path.isdir(d):
            raise ApiError("The server folder does not exist yet")
        os.makedirs(BACKUP_DIR, exist_ok=True)
        if SERVER.running():
            mark = SERVER.seq
            try:
                SERVER.send("save-all flush", echo=False)
                t = time.time()
                while time.time() - t < 20 and not any("Saved the" in l for _, l in SERVER.lines_since(mark)):
                    time.sleep(0.5)
                SERVER.send("save-off", echo=False)
                frozen = True
            except ApiError:
                pass
        files = list(iter_files(d, skip=("logs", "cache", "crash-reports", QUEUE_DIR)))
        name = f"backup-{time.strftime('%Y%m%d-%H%M%S')}-{label}.zip"
        tmp = os.path.join(BACKUP_DIR, name + ".part")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, fp in enumerate(files):
                try:
                    zf.write(fp, os.path.relpath(fp, d))
                except OSError:
                    pass
                if job is not None and i % 25 == 0:
                    job["progress"] = i / max(len(files), 1)
        os.replace(tmp, os.path.join(BACKUP_DIR, name))
        keep = int(load_cfg()["backup_keep"])
        auto = [b for b in list_backups() if re.search(r"-(auto|restart)\.zip$", b["name"])]
        for b in auto[keep:]:
            try:
                os.remove(os.path.join(BACKUP_DIR, b["name"]))
            except OSError:
                pass
        notify("backup", f"💾 Backup saved: {name}")
        return f"Backup saved: {name}"
    except Exception as e:
        notify("backup", f"⚠️ Backup failed: {e}")
        raise
    finally:
        if frozen:
            try:
                SERVER.send("save-on", echo=False)
            except ApiError:
                pass
        BACKUP_LOCK.release()


# ---------------------------------------------------------------- scheduler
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
    SERVER.restart()


def scheduler():
    done = set()
    while True:
        time.sleep(5)
        try:
            c = load_cfg()
            now = datetime.datetime.now()
            warn = 300 if c["restart_warn"] else 0
            for t in c["restart_times"]:
                h, m = map(int, t.split(":"))
                target = now.replace(hour=h, minute=m, second=0, microsecond=0)
                delta = (target - now).total_seconds()
                key = ("r", target.isoformat())
                if key not in done and -30 <= delta <= warn:
                    done.add(key)
                    threading.Thread(target=restart_sequence, args=(target, c), daemon=True).start()
            if c["backup_enabled"] and valid_hhmm(c["backup_time"]):
                h, m = map(int, c["backup_time"].split(":"))
                target = now.replace(hour=h, minute=m, second=0, microsecond=0)
                key = ("b", target.isoformat())
                if key not in done and 0 <= (now - target).total_seconds() <= 60:
                    done.add(key)

                    def go():
                        try:
                            make_backup("auto")
                        except Exception as e:
                            SERVER.add(f"[panel] Scheduled backup failed: {e}")
                    threading.Thread(target=go, daemon=True).start()
            if len(done) > 60:
                done.clear()
        except Exception:
            traceback.print_exc()


# ---------------------------------------------------------------- server software installer
def vkey(v):
    return tuple(int(x) if x.isdigit() else -1 for x in re.split(r"[.\-]", v))


def jar_versions(t):
    if t in ("paper", "folia"):
        r = http_json(f"https://fill.papermc.io/v3/projects/{t}")
        vs = [v for group in r["versions"].values() for v in group]
        return sorted(set(vs), key=vkey, reverse=True)
    if t == "purpur":
        return sorted(http_json("https://api.purpurmc.org/v2/purpur")["versions"], key=vkey, reverse=True)
    if t == "vanilla":
        return [v["id"] for v in http_json("https://launchermeta.mojang.com/mc/game/version_manifest_v2.json")["versions"] if v["type"] == "release"]
    if t == "fabric":
        return [g["version"] for g in http_json("https://meta.fabricmc.net/v2/versions/game") if g.get("stable")]
    raise ApiError("Unknown server software")


def jar_install(t, ver, job):
    if SERVER.running():
        raise ApiError("Stop the server before installing new server software", 409)
    d = server_dir()
    os.makedirs(d, exist_ok=True)
    dest = os.path.join(d, "server.jar")
    if t in ("paper", "folia"):
        builds = http_json(f"https://fill.papermc.io/v3/projects/{t}/versions/{urllib.parse.quote(ver)}/builds")
        if not builds:
            raise ApiError("No builds exist for that version")
        builds.sort(key=lambda b: b.get("id", 0), reverse=True)
        b = ([x for x in builds if x.get("channel") == "STABLE"] or builds)[0]
        dl = b["downloads"]["server:default"]
        download(dl["url"], dest, job, (dl.get("checksums") or {}).get("sha256"), "sha256")
    elif t == "purpur":
        download(f"https://api.purpurmc.org/v2/purpur/{urllib.parse.quote(ver)}/latest/download", dest, job)
    elif t == "vanilla":
        man = http_json("https://launchermeta.mojang.com/mc/game/version_manifest_v2.json")
        entry = next((v for v in man["versions"] if v["id"] == ver), None)
        if not entry:
            raise ApiError("Unknown Minecraft version")
        srv = http_json(entry["url"])["downloads"]["server"]
        download(srv["url"], dest, job, srv.get("sha1"), "sha1")
    elif t == "fabric":
        loader = next(x["version"] for x in http_json("https://meta.fabricmc.net/v2/versions/loader") if x.get("stable"))
        inst = next(x["version"] for x in http_json("https://meta.fabricmc.net/v2/versions/installer") if x.get("stable"))
        download(f"https://meta.fabricmc.net/v2/versions/loader/{urllib.parse.quote(ver)}/{loader}/{inst}/server/jar", dest, job)
    else:
        raise ApiError("Unknown server software")
    c = load_cfg()
    c["jar"] = "server.jar"
    save_cfg(c)
    return f"Installed {t} {ver} as server.jar"


# ---------------------------------------------------------------- modrinth
LOADERS = {"paper": ["paper", "spigot", "bukkit"], "purpur": ["purpur", "paper", "spigot", "bukkit"],
           "spigot": ["spigot", "bukkit"], "bukkit": ["bukkit"], "folia": ["folia"],
           "fabric": ["fabric"], "forge": ["forge"], "neoforge": ["neoforge"], "quilt": ["quilt", "fabric"],
           "datapack": ["datapack"]}
_reg_lock = threading.Lock()


def reg_load():
    try:
        with open(REG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def reg_save(r):
    with open(REG_PATH, "w", encoding="utf-8") as f:
        json.dump(r, f, indent=1)


def type_dir(typ):
    if typ == "plugin":
        rel = "plugins"
    elif typ == "mod":
        rel = "mods"
    elif typ == "datapack":
        rel = (prop("level-name", "world") or "world") + "/datapacks"
    else:
        raise ApiError("Unknown content type")
    return safe_path(rel)


def sha512_file(p):
    h = hashlib.sha512()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def mr_pick(pid, loader, gv, ignore):
    params = {"loaders": json.dumps(LOADERS.get(loader, [loader]))}
    if gv and not ignore:
        params["game_versions"] = json.dumps([gv])
    vs = http_json(f"{MR}/project/{pid}/version?" + urllib.parse.urlencode(params))
    if not vs:
        return None
    return ([v for v in vs if v.get("version_type") == "release"] or vs)[0]


# ---------------------------------------------------------------- plugin / mod swapping and the update queue
QUEUE_DIR = "update-queue"  # inside the server folder, so every server keeps its own queue
QUEUE_TYPES = ("plugin", "mod")


def queue_root():
    return os.path.join(server_dir(), QUEUE_DIR)


def queue_load():
    try:
        with open(os.path.join(queue_root(), "queue.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def queue_save(q):
    os.makedirs(queue_root(), exist_ok=True)
    path = os.path.join(queue_root(), "queue.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(q, f, indent=1)
    os.replace(path + ".tmp", path)


def temp_jar_path():
    d = os.path.join(queue_root(), "tmp")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, uuid.uuid4().hex + ".jar")


def discard(path):
    try:
        os.remove(path)
    except OSError:
        pass


def jar_id(path, typ):
    """The plugin name / mod id written inside a jar, so a new version is matched even if the file name changed."""
    def yml(z, n):
        m = re.search(r"^name:[ \t]*['\"]?([^'\"#\r\n]+)", z.read(n).decode("utf-8-sig", "replace"), re.M)
        return m and m.group(1).strip()

    def toml(z, n):
        text = z.read(n).decode("utf-8-sig", "replace")
        m = re.search(r"\[\[mods\]\][^\[]*?^\s*modId\s*=\s*[\"']([^\"']+)", text, re.M)
        return m and m.group(1)

    plugin = [("paper-plugin.yml", yml), ("plugin.yml", yml)]
    mod = [("fabric.mod.json", lambda z, n: json.loads(z.read(n), strict=False).get("id")),
           ("quilt.mod.json", lambda z, n: json.loads(z.read(n), strict=False)["quilt_loader"]["id"]),
           ("META-INF/neoforge.mods.toml", toml), ("META-INF/mods.toml", toml)]
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            for n, read in (plugin if typ == "plugin" else mod):
                if n in names:
                    found = read(z, n)
                    if found:
                        return str(found).lower()
    except Exception:
        pass
    return ""


def base_name(n):
    return n[:-9] if n.endswith(".disabled") else n


def old_files(typ, name, ident, replaces=(), project_id=None):
    """Installed files that the new jar takes the place of."""
    d = type_dir(typ)
    if not os.path.isdir(d):
        return []
    wanted = {name} | {base_name(x) for x in replaces}
    if project_id:
        wanted |= {k for k, m in reg_load().get(typ, {}).items() if m.get("project_id") == project_id}
    out = []
    for n in os.listdir(d):
        b = base_name(n)
        if b.lower().endswith(".jar") and os.path.isfile(os.path.join(d, n)):
            if b in wanted or (ident and jar_id(os.path.join(d, n), typ) == ident):
                out.append(n)
    return sorted(out)


def swap_jar(typ, src, name, olds, meta=None):
    """Move the old jar(s) aside into update-queue/previous and the new one in. Undoes itself on failure."""
    d = type_dir(typ)
    os.makedirs(d, exist_ok=True)
    prev = os.path.join(queue_root(), "previous", typ)
    os.makedirs(prev, exist_ok=True)
    final = name + (".disabled" if olds and all(n.endswith(".disabled") for n in olds) else "")
    moved = []
    try:
        for n in olds:
            os.replace(os.path.join(d, n), os.path.join(prev, n))
            moved.append(n)
        os.replace(src, os.path.join(d, final))
    except OSError:
        for n in moved:
            os.replace(os.path.join(prev, n), os.path.join(d, n))
        raise ApiError("The old file is in use. Queue the update, or stop the server first.", 409)
    with _reg_lock:
        reg = reg_load()
        t = reg.setdefault(typ, {})
        for n in olds:
            t.pop(base_name(n), None)
        t.pop(name, None)
        if meta:
            t[name] = meta
        reg_save(reg)


def queue_drop(typ, names, ident=""):
    """Forget queued updates that target any of these files (or this plugin). Call with SERVER.lock held."""
    names = {base_name(n) for n in names}
    q, keep = queue_load(), []
    for e in q:
        theirs = {base_name(n) for n in e["replaces"]} | {e["name"]}
        if e["type"] == typ and (theirs & names or (ident and e["ident"] == ident)):
            discard(os.path.join(queue_root(), e["file"]))
        else:
            keep.append(e)
    if len(keep) != len(q):
        queue_save(keep)


def should_queue(mode):
    return SERVER.running() and (mode == "queue" or (mode != "now" and load_cfg()["queue_mode"]))


def commit_jar(typ, src, name, replaces=(), meta=None, mode=""):
    """Install a freshly downloaded or uploaded jar now, or hold it for the next restart. Returns True if queued."""
    with SERVER.lock:  # the server cannot start while we are deciding
        ident = jar_id(src, typ)
        olds = old_files(typ, name, ident, replaces, (meta or {}).get("project_id"))
        if typ in QUEUE_TYPES and olds and should_queue(mode):
            queue_drop(typ, olds + [name], ident)
            eid = uuid.uuid4().hex[:12]
            rel = f"{typ}/{eid}/{name}"
            dest = os.path.join(queue_root(), rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            os.replace(src, dest)
            q = queue_load()
            q.append({"id": eid, "type": typ, "name": name, "file": rel, "ident": ident,
                      "replaces": olds, "meta": meta, "added": int(time.time())})
            queue_save(q)
            SERVER.add(f"[panel] Queued for the next restart: {name}")
            return True
        swap_jar(typ, src, name, olds, meta)
        queue_drop(typ, olds + [name], ident)
        return False


def apply_queue():
    """Runs just before every server start: manual, scheduled, after a crash, or when the panel starts."""
    left = []
    q = queue_load()
    for e in q:
        try:
            src = os.path.join(queue_root(), e["file"])
            if not os.path.isfile(src):
                SERVER.add(f"[panel] Queued file is missing, skipped: {e['name']}")
                continue
            olds = old_files(e["type"], e["name"], e["ident"], e["replaces"], (e["meta"] or {}).get("project_id"))
            swap_jar(e["type"], src, e["name"], olds, e["meta"])
            SERVER.add(f"[panel] Applied queued update: {e['name']}")
        except Exception as ex:
            left.append(e)
            SERVER.add(f"[panel] Could not apply queued update {e['name']}: {ex}")
    if q:
        queue_save(left)


def mr_install_version(v, typ, title, job=None, replace=None, mode=""):
    """Returns (file name, queued)."""
    f = next((x for x in v["files"] if x.get("primary")), v["files"][0])
    name = os.path.basename(f["filename"])
    meta = {"project_id": v["project_id"], "title": title, "version": v.get("version_number", "")}
    replaces = [replace] if replace else []
    sha = (f.get("hashes") or {}).get("sha512")
    if typ in QUEUE_TYPES:
        tmp = temp_jar_path()
        try:
            download(f["url"], tmp, job, sha, "sha512")
            return name, commit_jar(typ, tmp, name, replaces, meta, mode)
        finally:
            discard(tmp)
    dest = type_dir(typ)  # datapacks are never queued
    os.makedirs(dest, exist_ok=True)
    download(f["url"], os.path.join(dest, name), job, sha, "sha512")
    with _reg_lock:
        reg = reg_load()
        t = reg.setdefault(typ, {})
        for old, m in list(t.items()):
            if (m.get("project_id") == v["project_id"] or old == replace) and old != name:
                t.pop(old, None)
                discard(os.path.join(dest, old))
        t[name] = meta
        reg_save(reg)
    if replace and replace != name:
        discard(os.path.join(dest, replace))
    return name, False


def mr_install(b, job):
    typ, loader, gv = b.get("type", "plugin"), b.get("loader", "paper"), b.get("version", "")
    ignore, pid, title = bool(b.get("ignore_version")), b["project_id"], b.get("title") or b["project_id"]
    v = mr_pick(pid, loader, gv, ignore)
    if not v:
        raise ApiError(f"No version of {title} for {loader}" + (f" on Minecraft {gv}" if gv and not ignore else "") +
                       ". Tick 'ignore game version' to install the newest one anyway.")
    reg = reg_load().get(typ, {})
    have = {m.get("project_id") for m in reg.values()}
    extra = []
    for dep in v.get("dependencies", []):
        if dep.get("dependency_type") != "required" or not dep.get("project_id") or dep["project_id"] in have:
            continue
        try:
            dv = http_json(f"{MR}/version/{dep['version_id']}") if dep.get("version_id") else mr_pick(dep["project_id"], loader, gv, ignore)
            if dv:
                dt = http_json(f"{MR}/project/{dep['project_id']}").get("title", "dependency")
                extra.append(mr_install_version(dv, typ, dt, mode=b.get("mode", ""))[0])
        except ApiError:
            extra.append("(a dependency could not be installed)")
    name, queued = mr_install_version(v, typ, title, job, mode=b.get("mode", ""))
    return (f"Queued {title} ({name}) for the next restart" if queued else f"Installed {title} ({name})") + (f" plus {len(extra)} required dependenc{'y' if len(extra) == 1 else 'ies'}" if extra else "")


def mr_files(typ):
    d = type_dir(typ)
    ext = ".zip" if typ == "datapack" else ".jar"
    out = []
    if os.path.isdir(d):
        reg = reg_load().get(typ, {})
        queued = {base_name(n): e["name"] for e in queue_load() if e["type"] == typ for n in e["replaces"]}
        for n in sorted(os.listdir(d), key=str.lower):
            base = n[:-9] if n.endswith(".disabled") else n
            p = os.path.join(d, n)
            if os.path.isfile(p) and base.lower().endswith(ext):
                st = os.stat(p)
                m = reg.get(base, {})
                out.append({"name": n, "enabled": not n.endswith(".disabled"), "size": st.st_size, "mtime": int(st.st_mtime),
                            "title": m.get("title"), "version": m.get("version"), "project_id": m.get("project_id"),
                            "queued": queued.get(base)})
    return out


# ---------------------------------------------------------------- http layer
ROUTES, OPEN = {}, set()
SESSIONS, FAILS = {}, {}
SETUP_CODE = secrets.token_hex(6)
MIME = {".js": "application/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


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
    SESSIONS.clear()


def new_session(h, name="owner"):
    tok = secrets.token_urlsafe(32)
    SESSIONS[tok] = (time.time() + 7 * 86400, name)
    h.set_cookie = f"mcp_session={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={7 * 86400}"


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
        expires, name = SESSIONS.get(m.group(1), (0, "")) if m else (0, "")
        if expires <= time.time():
            return None
        if name == "owner":
            return name, "owner"
        u = load_cfg()["users"].get(name)
        return (name, u["role"]) if u else None

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _static(self, path):
        path = "/index.html" if path == "/" else path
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
            if u.path not in OPEN:
                user = self._user()
                if not user:
                    raise ApiError("Please log in", 401)
                if user[1] != "owner" and (method, u.path) not in ROLE_ACCESS.get(user[1], ()):
                    raise ApiError("Your role doesn't allow that", 403)
                self.role = user[1]
            body = {}
            if method == "POST" and not fn.raw:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 20 * 1024 * 1024:
                    raise ApiError("Request too large", 413)
                raw = self.rfile.read(n) if n else b""
                self._body_read = True
                body = json.loads(raw) if raw else {}
            res = fn(self, q, body)
            if res is not None:
                self._json(res)
        except ApiError as e:
            if method == "POST" and not self._body_read:
                drain(self)
            self._json({"error": str(e)}, e.code)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except OSError as e:
            self._json({"error": f"File error: {e.strerror or e}"}, 400)
        except Exception as e:
            traceback.print_exc()
            try:
                self._json({"error": f"Internal error: {e}"}, 500)
            except Exception:
                pass


# What non-owners may call. Anything not listed is owner only.
_VIEW = {("GET", "/api/status")}
ROLE_ACCESS = {"viewer": _VIEW,
               "moderator": _VIEW | {("GET", "/api/console"), ("POST", "/api/power"),
                                     ("GET", "/api/players"), ("POST", "/api/players")}}


# ---- auth
@route("GET", "/api/auth/state", open=True)
def r_auth_state(h, q, b):
    return {"setup": not load_cfg()["pw_hash"], "logged_in": bool(h._user()), "role": (h._user() or ("", ""))[1], "version": VERSION}


@route("POST", "/api/auth/setup", open=True)
def r_setup(h, q, b):
    if load_cfg()["pw_hash"]:
        raise ApiError("A password is already set", 409)
    if not hmac.compare_digest(str(b.get("code", "")).strip(), SETUP_CODE):
        raise ApiError("Wrong setup code. It is printed in the terminal window where the panel is running.", 403)
    pw = str(b.get("password", ""))
    if len(pw) < 6:
        raise ApiError("Use at least 6 characters")
    set_password(pw)
    new_session(h)
    return {"ok": True}


@route("POST", "/api/auth/login", open=True)
def r_login(h, q, b):
    ip = h.client_address[0]
    cnt, until = FAILS.get(ip, (0, 0))
    if until > time.time():
        raise ApiError("Too many wrong passwords. Try again in a few minutes.", 429)
    c = load_cfg()
    name = str(b.get("username", "")).strip().lower() or "owner"
    u = c if name == "owner" else c["users"].get(name)
    if u and u.get("pw_hash") and hmac.compare_digest(hash_pw(str(b.get("password", "")), u["pw_salt"]), u["pw_hash"]):
        FAILS.pop(ip, None)
        new_session(h, name)
        return {"ok": True}
    cnt += 1
    FAILS[ip] = (cnt, time.time() + 300 if cnt >= 8 else 0)
    time.sleep(1)
    raise ApiError("Wrong username or password", 403)


@route("POST", "/api/auth/logout", open=True)
def r_logout(h, q, b):
    m = re.search(r"mcp_session=([\w\-]+)", h.headers.get("Cookie", ""))
    if m:
        SESSIONS.pop(m.group(1), None)
    h.set_cookie = "mcp_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
    return {"ok": True}


@route("POST", "/api/auth/password")
def r_password(h, q, b):
    c = load_cfg()
    if not hmac.compare_digest(hash_pw(str(b.get("old", "")), c["pw_salt"]), c["pw_hash"]):
        raise ApiError("Current password is wrong", 403)
    if len(str(b.get("new", ""))) < 6:
        raise ApiError("Use at least 6 characters")
    set_password(b["new"])
    new_session(h)
    return {"ok": True}


# ---- status / power / console
@route("GET", "/api/status")
def r_status(h, q, b):
    return SERVER.info()


@route("POST", "/api/power")
def r_power(h, q, b):
    a = b.get("action")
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


# ---- settings
def public_cfg():
    c = load_cfg()
    c.pop("pw_hash", None)
    c.pop("pw_salt", None)
    for k in ("users", "discord_webhook", "discord_token"):
        c.pop(k, None)
    c["command"] = " ".join(build_cmd(c))
    c["server_dir_abs"] = server_dir()
    return c


@route("GET", "/api/settings")
def r_settings(h, q, b):
    return public_cfg()


@route("POST", "/api/settings")
def r_settings_save(h, q, b):
    c = load_cfg()
    old_net = (c["host"], c["port"])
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
        elif k in ("port", "backup_keep", "stop_timeout"):
            v = int(v)
            if not (1 <= v <= (65535 if k == "port" else 9999)):
                raise ApiError(f"Invalid value for {k}")
        elif k in ("auto_start", "restart_on_crash", "restart_warn", "backup_enabled", "backup_before_restart", "queue_mode"):
            v = bool(v)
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
    save_cfg(c)
    out = public_cfg()
    out["panel_restart_needed"] = (c["host"], c["port"]) != old_net
    return out


@route("GET", "/api/java")
def r_java(h, q, b):
    j = load_cfg()["java_path"] or "java"
    try:
        r = subprocess.run([j, "-version"], capture_output=True, text=True, timeout=15,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return {"ok": r.returncode == 0, "text": (r.stderr or r.stdout).strip()}
    except FileNotFoundError:
        return {"ok": False, "text": f"Java was not found ('{j}'). Install Java 21 or newer, or set its full path."}
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": "Java did not answer in time"}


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
            try:
                st = e.stat()
                d = e.is_dir()
                items.append({"name": e.name, "dir": d, "size": 0 if d else st.st_size, "mtime": int(st.st_mtime)})
            except OSError:
                pass
    items.sort(key=lambda i: (not i["dir"], i["name"].lower()))
    return {"path": rel_of(p), "items": items}


@route("GET", "/api/files/read")
def f_read(h, q, b):
    p = safe_path(q.get("path", ""))
    if not os.path.isfile(p):
        raise ApiError("File not found", 404)
    if os.path.getsize(p) > 2 * 1024 * 1024:
        raise ApiError("This file is larger than 2 MB. Download it instead.", 413)
    with open(p, "rb") as f:
        data = f.read()
    if b"\x00" in data[:8192]:
        raise ApiError("This looks like a binary file, so it can't be edited here", 415)
    try:
        text, enc = data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        text, enc = data.decode("latin-1"), "latin-1"
    crlf = "\r\n" in text
    return {"content": text.replace("\r\n", "\n"), "encoding": enc, "crlf": crlf}


@route("POST", "/api/files/write")
def f_write(h, q, b):
    p = safe_path(b.get("path", ""))
    if os.path.isdir(p):
        raise ApiError("That is a folder")
    text = str(b.get("content", "")).replace("\r\n", "\n")
    if b.get("crlf"):
        text = text.replace("\n", "\r\n")
    enc = b.get("encoding") if b.get("encoding") in ("utf-8", "latin-1") else "utf-8"
    with open(p, "wb") as f:
        f.write(text.encode(enc, errors="replace"))
    return {"ok": True}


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
    for rel in b.get("paths", []):
        p = safe_path(rel)
        if os.path.normcase(p) == os.path.normcase(os.path.realpath(server_dir())):
            raise ApiError("You can't delete the server folder itself")
        try:
            shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
        except OSError:
            errs += 1
    if errs:
        raise ApiError(f"{errs} item(s) could not be deleted (are they in use by the running server?)")
    return {"ok": True}


@route("POST", "/api/files/rename")
def f_rename(h, q, b):
    p = safe_path(b.get("path", ""))
    dst = os.path.join(os.path.dirname(p), valid_name(b.get("name")))
    if os.path.exists(dst):
        raise ApiError("Something with that name already exists", 409)
    os.rename(p, dst)
    return {"ok": True}


@route("POST", "/api/files/transfer")
def f_transfer(h, q, b):
    dest = safe_path(b.get("dest", ""))
    os.makedirs(dest, exist_ok=True)
    copy = b.get("op") == "copy"
    for rel in b.get("paths", []):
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
    paths = [safe_path(x) for x in b.get("paths", [])]
    if not paths:
        raise ApiError("Nothing selected")
    parent = os.path.dirname(paths[0])
    name = valid_name(b.get("name") or "archive.zip")
    name = name if name.lower().endswith(".zip") else name + ".zip"
    target = os.path.join(parent, name)
    if os.path.exists(target):
        raise ApiError("A file with that name already exists", 409)

    def work(job):
        files = []
        for p in paths:
            files += list(iter_files(p)) if os.path.isdir(p) else [p]
        with zipfile.ZipFile(target + ".part", "w", zipfile.ZIP_DEFLATED) as zf:
            for i, fp in enumerate(files):
                try:
                    zf.write(fp, os.path.relpath(fp, parent))
                except OSError:
                    pass
                job["progress"] = i / max(len(files), 1)
        os.replace(target + ".part", target)
        return f"Created {name}"
    run_job(f"Zip {name}", work)
    return {"ok": True}


@route("POST", "/api/files/unzip")
def f_unzip(h, q, b):
    p = safe_path(b.get("path", ""))
    if not zipfile.is_zipfile(p):
        raise ApiError("That is not a zip file")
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
    receive(h, tmp)
    os.replace(tmp, target)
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
    if SERVER.running():
        raise ApiError("Stop the Minecraft server before updating the panel", 409)
    with SERVER.lock:
        if SERVER.running():
            raise ApiError("Stop the Minecraft server before updating the panel", 409)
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
    with SERVER.lock:
        SERVER.log.clear()
        SERVER.players.clear()
        SERVER.mc_version = info["version"] or ""
    SERVER.add("[panel] Now using server folder " + info["path"])
    SERVER.load_tail()
    return public_cfg()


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
    return {"items": mr_files(q.get("type", "plugin")), "dir": rel_of(type_dir(q.get("type", "plugin")))}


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
    os.remove(p)
    with SERVER.lock:  # otherwise a queued update would bring the plugin back
        queue_drop(typ, [n])
    with _reg_lock:
        reg = reg_load()
        reg.get(typ, {}).pop(n[:-9] if n.endswith(".disabled") else n, None)
        reg_save(reg)
    return {"ok": True}


@route("GET", "/api/mr/updates")
def mr_updates(h, q, b):
    typ, loader, gv = q.get("type", "plugin"), q.get("loader", "paper"), q.get("version", "")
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
    for hs, name in hashes.items():
        c, l = cur.get(hs), lat.get(hs)
        if not c:
            out.append({"file": name, "known": False})
            continue
        up = bool(l and l["id"] != c["id"] and l["date_published"] > c["date_published"])
        out.append({"file": name, "known": True, "title": titles.get(c["project_id"], name), "current": c.get("version_number"),
                    "latest": l.get("version_number") if l else None, "update": up, "version_id": l["id"] if up else None,
                    "project_id": c["project_id"]})
    return {"items": out}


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


# ---- users
@route("GET", "/api/users")
def users_list(h, q, b):
    return {"items": [{"name": n, "role": u["role"]} for n, u in sorted(load_cfg()["users"].items())]}


@route("POST", "/api/users")
def users_save(h, q, b):
    name, role, pw = str(b.get("name", "")).strip().lower(), b.get("role"), str(b.get("password", ""))
    if not re.fullmatch(r"[a-z0-9_\-]{2,24}", name) or name == "owner":
        raise ApiError("Use 2-24 letters or numbers (not 'owner')")
    with _cfg_lock:
        c = load_cfg()
        users = dict(c["users"])
        if b.get("delete"):
            users.pop(name, None)
        else:
            if role not in ROLE_ACCESS or len(pw) < 6:
                raise ApiError("Pick a role and a password of at least 6 characters")
            salt = secrets.token_hex(16)
            users[name] = {"role": role, "pw_salt": salt, "pw_hash": hash_pw(pw, salt)}
        c["users"] = users
        save_cfg(c)
    for tok, s in list(SESSIONS.items()):
        if s[1] == name:
            SESSIONS.pop(tok, None)
    return {"ok": True}


# ---- players
PLAYER_CMDS = {"kick": "kick", "ban": "ban", "unban": "pardon", "op": "op", "deop": "deop",
               "allow": "whitelist add", "unallow": "whitelist remove"}


def player_names(file):
    try:
        with open(os.path.join(server_dir(), file), encoding="utf-8") as f:
            return sorted(x["name"] for x in json.load(f))
    except (OSError, ValueError, KeyError, TypeError):
        return []


@route("GET", "/api/players")
def players_get(h, q, b):
    return {"online": sorted(SERVER.players), "ops": player_names("ops.json"),
            "whitelist": player_names("whitelist.json"), "banned": player_names("banned-players.json")}


@route("POST", "/api/players")
def players_post(h, q, b):
    action, name = b.get("action"), str(b.get("name", "")).strip()
    if action not in PLAYER_CMDS or not re.fullmatch(r"\.?\w{1,16}", name):
        raise ApiError("Enter a valid player name")
    if action in ("op", "deop") and h.role != "owner":
        raise ApiError("Only the owner can change operators", 403)
    SERVER.send(f"{PLAYER_CMDS[action]} {name}")
    return {"ok": True}


# ---- discord settings (secrets are never sent back to the browser)
@route("GET", "/api/discord")
def discord_get(h, q, b):
    c = load_cfg()
    return {"webhook_set": bool(c["discord_webhook"]), "token_set": bool(c["discord_token"]),
            "channel": c["discord_channel"], "events": c["discord_events"], "all": EVENTS}


@route("POST", "/api/discord")
def discord_save(h, q, b):
    rules = {"webhook": r"https://(ptb\.|canary\.)?discord(app)?\.com/api/webhooks/\d+/[\w\-]+",
             "token": r"[\w\-.]{40,}", "channel": r"\d{15,22}"}
    with _cfg_lock:
        c = load_cfg()
        for k, rule in rules.items():
            v = str(b.get(k, "")).strip()
            if v and not re.fullmatch(rule, v):
                raise ApiError(f"That {k} doesn't look right")
            if v:
                c["discord_" + k] = v
        if b.get("clear"):
            c["discord_webhook"] = c["discord_token"] = c["discord_channel"] = ""
        c["discord_events"] = [e for e in b.get("events", []) if e in EVENTS]
        save_cfg(c)
    return {"ok": True}


@route("POST", "/api/discord/test")
def discord_test(h, q, b):
    discord_send("🌸 Test message from Cherry Server Panel")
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
        with open(CUSTOM_PATH + ".tmp", "w", encoding="utf-8") as f:
            json.dump(out, f)
        os.replace(CUSTOM_PATH + ".tmp", CUSTOM_PATH)
    return {"ok": True}


# ---- backups
@route("GET", "/api/backups")
def bk_list(h, q, b):
    return {"items": list_backups(), "running": BACKUP_LOCK.locked()}


def bk_path(name):
    if not re.fullmatch(r"[\w.\- ]+\.zip", str(name)):
        raise ApiError("Bad backup name")
    p = os.path.join(BACKUP_DIR, name)
    if not os.path.isfile(p):
        raise ApiError("Backup not found", 404)
    return p


@route("POST", "/api/backups/create")
def bk_create(h, q, b):
    if BACKUP_LOCK.locked():
        raise ApiError("A backup is already running", 409)
    run_job("Backup", lambda j: make_backup("manual", j))
    return {"ok": True}


@route("POST", "/api/backups/delete")
def bk_delete(h, q, b):
    os.remove(bk_path(b.get("name")))
    return {"ok": True}


@route("GET", "/api/backups/download")
def bk_download(h, q, b):
    p = bk_path(q.get("name"))
    send_stream(h, open(p, "rb"), os.path.getsize(p), os.path.basename(p))


@route("POST", "/api/backups/restore")
def bk_restore(h, q, b):
    p = bk_path(b.get("name"))
    if SERVER.running():
        raise ApiError("Stop the server before restoring a backup", 409)

    def work(job):
        job["message"] = "Saving a safety backup first"
        make_backup("before-restore")
        safe_extract(p, server_dir(), job)
        return "Backup restored"
    run_job("Restore backup", work)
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


def relaunch():
    """Run the updated panel and wait for it, so start.bat / start.sh keep working unchanged."""
    child = subprocess.Popen([sys.executable, os.path.join(BASE, "panel.py")], cwd=BASE)
    signal.signal(signal.SIGTERM, lambda *a: child.terminate())
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:  # the new panel gets it too and shuts down cleanly
            pass


def main():
    global HTTPD
    c = load_cfg()
    os.makedirs(server_dir(), exist_ok=True)
    SERVER.load_tail()
    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=monitor, daemon=True).start()
    if c["auto_start"]:
        threading.Timer(2, SERVER.start_safe).start()
    try:
        httpd = ThreadingHTTPServer((c["host"], int(c["port"])), Handler)
    except OSError as e:
        print(f"\nCould not open port {c['port']}: {e}\nIs the panel already running? You can change the port in panel_config.json.")
        sys.exit(1)
    httpd.daemon_threads = True
    HTTPD = httpd
    print("=" * 60)
    print(f"  Cherry Server Panel {VERSION} is running")
    print(f"  On this PC:      http://localhost:{c['port']}")
    print(f"  On your network: http://{lan_ip()}:{c['port']}")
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
        if SERVER.running():
            print("Stopping the Minecraft server (this can take a moment)...")
            SERVER.stop(wait=True)
    if RESTART_PANEL:
        httpd.server_close()
        print("Restarting the updated panel...")
        sys.exit(relaunch())


if __name__ == "__main__":
    main()
