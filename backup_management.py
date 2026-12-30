"""Backup Management service extracted from the panel composition root."""
import contextlib
import json
import os
import threading
import time
from typing import TYPE_CHECKING

_OWN_EXPORTS = frozenset(('SNAPSHOT_READY', 'backup_status', 'backup_files', 'backup_member_name', 'backup_world_dirs', 'list_backups', 'make_backup',))
__all__ = tuple(_OWN_EXPORTS)

if TYPE_CHECKING:
    from panel import *

def bind_runtime(namespace, preserve=None):
    """Refresh dependencies supplied by panel.py while keeping this module's implementation symbols local."""
    globals().update({name: value for name, value in namespace.items()
                     if not name.startswith("__") and name != preserve})


# ---------------------------------------------------------------- backups
BACKUP_LOCK = threading.Lock()
# Set once a backup only reads its private snapshot, so the server may stop and start freely.
SNAPSHOT_READY = threading.Event()
SNAPSHOT_DIR = ".snapshot"
# Already compressed: deflating these again costs a lot of CPU for almost nothing.
STORED_EXTENSIONS = (".jar", ".zip", ".gz", ".png", ".jpg", ".jpeg", ".ogg", ".zst", ".7z")
BACKUP_TYPES = ("full", "world", "config")
BACKUP_SKIP = ("logs", "cache", "crash-reports", "update-queue", ".cherry-server.lock")
# Files the running Minecraft server keeps exclusively locked (Windows raises "Permission denied"
# when anything else tries to read them). They hold no data worth backing up.
BACKUP_SKIP_FILES = frozenset(("session.lock",))


def _backup_skip(directory):
    """Root-level names to leave out, including the backup folder itself when it lives inside the server folder."""
    skip = set(BACKUP_SKIP)
    try:
        backup_dir = os.path.realpath(BACKUP_DIR)
        root = os.path.realpath(directory)
        if os.path.normcase(os.path.dirname(backup_dir)) == os.path.normcase(root):
            skip.add(os.path.basename(backup_dir))
    except (OSError, ValueError):
        pass
    return tuple(skip)
CONFIG_EXTENSIONS = {".cfg", ".conf", ".ini", ".json", ".properties", ".toml", ".txt", ".yml", ".yaml"}


def _backup_iter_files(root, skip=()):
    def inaccessible(error):
        path = error.filename or root
        raise ApiError(f"Could not access server folder '{path}' while preparing the backup: {error}") from error

    for directory, dirs, files in os.walk(root, onerror=inaccessible):
        if os.path.normcase(directory) == os.path.normcase(root) and skip:
            dirs[:] = [name for name in dirs if name not in skip]
        for name in files:
            if os.path.normcase(directory) == os.path.normcase(root) and name in skip:
                continue
            if name in BACKUP_SKIP_FILES or name.lower().endswith((".lck", ".lock")):
                continue
            yield os.path.join(directory, name)


def _backup_locked(path):
    """True when another program holds the file locked (Windows then refuses to read it).

    Java servers and plugins lock files with byte-range locks: opening works, reading fails."""
    try:
        with open(path, "rb") as f:
            f.read(1)
    except PermissionError:
        return True
    except OSError:
        return False
    return False


def backup_world_dirs(directory):
    properties = dict(read_props() or [])
    level = properties.get("level-name", "world") or "world"
    root = os.path.realpath(directory)
    base = os.path.realpath(os.path.join(root, level))
    nr, nb = os.path.normcase(root), os.path.normcase(base)
    prefix = nr if nr.endswith(os.sep) else nr + os.sep
    if nb == nr or not nb.startswith(prefix):
        raise ApiError("The configured world folder is outside the server directory")
    roots = [base, os.path.realpath(base + "_nether"), os.path.realpath(base + "_the_end")]
    return [path for path in roots if
            os.path.normcase(path).startswith(prefix) and os.path.isdir(path)]


def backup_files(directory, backup_type="full"):
    if backup_type not in BACKUP_TYPES:
        raise ApiError("Choose a full, world-only or configuration-only backup")
    all_files = list(_backup_iter_files(directory, skip=_backup_skip(directory)))
    if backup_type == "full":
        return all_files
    worlds = backup_world_dirs(directory)
    if backup_type == "world":
        files = [path for root in worlds for path in _backup_iter_files(root)]
        if not files:
            raise ApiError("No world folders were found; check the level-name in server.properties")
        return files
    world_paths = {os.path.normcase(os.path.realpath(path)) for path in worlds}
    files = []
    for path in all_files:
        if os.path.splitext(path)[1].lower() not in CONFIG_EXTENSIONS:
            continue
        real = os.path.normcase(os.path.realpath(path))
        if any(real.startswith(root + os.sep) or real == root for root in world_paths):
            continue
        files.append(path)
    if not files:
        raise ApiError("No server configuration files were found")
    return files


def backup_member_name(name):
    path = str(name).replace("\\", "/")
    parts = path.split("/")
    if (not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path) or
            any(part in ("", ".", "..") or ":" in part or "\x00" in part for part in parts)):
        raise ApiError("The backup contains an unsafe file path")
    return path


def list_backups():
    out = []
    try:
        for n in os.listdir(BACKUP_DIR):
            if n.endswith(".zip"):
                st = os.stat(os.path.join(BACKUP_DIR, n))
                stem = n[:-4]
                parts = stem.rsplit("-", 2)
                backup_type = parts[-2] if len(parts) == 3 and parts[-2] in BACKUP_TYPES else "full"
                out.append({"name": n, "size": st.st_size, "mtime": int(st.st_mtime),
                            "type": backup_type})
    except OSError:
        pass
    return sorted(out, key=lambda x: -x["mtime"])


@contextlib.contextmanager
def _background_priority():
    """Windows: give this thread low CPU and disk priority so the server goes first.

    Not done on Linux: an unprivileged thread cannot raise its priority again, and anything
    it starts later (such as the server after a restart) would inherit the low priority."""
    kernel = None
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentThread.restype = ctypes.c_void_p
        kernel.SetThreadPriority.argtypes = (ctypes.c_void_p, ctypes.c_int)
        kernel.SetThreadPriority(kernel.GetCurrentThread(), 0x00010000)  # THREAD_MODE_BACKGROUND_BEGIN
    try:
        yield
    finally:
        if kernel:
            kernel.SetThreadPriority(kernel.GetCurrentThread(), 0x00020000)  # THREAD_MODE_BACKGROUND_END


def _unchanged(source, copy):
    try:
        a, b = os.stat(source), os.stat(copy)
        if a.st_size != b.st_size or a.st_mtime_ns // 1000 != b.st_mtime_ns // 1000:
            return False
        if source.lower().endswith(".mca"):
            # The region header changes whenever a chunk is written, even if the file time lags behind.
            with open(source, "rb") as f, open(copy, "rb") as g:
                return f.read(8192) == g.read(8192)
        return True
    except OSError:
        return False


def _sync_snapshot(files, directory, snapshot, job=None):
    """Copy new and changed files into the snapshot. Returns the snapshot paths and the locked files."""
    staged, skipped = [], []
    for i, source in enumerate(files):
        relative = os.path.relpath(source, directory)
        target = os.path.join(snapshot, relative)
        if not _unchanged(source, target):
            if _backup_locked(source):
                skipped.append(relative)
                continue
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                for _ in range(3):  # a plugin may save the file while it is being copied
                    shutil.copy2(source, target)
                    if _unchanged(source, target):
                        break
            except FileNotFoundError:
                if not os.path.exists(source):  # temporary file that has gone away
                    continue
                raise ApiError(f"Could not copy server file '{source}' into the backup snapshot")
            except OSError as e:
                raise ApiError(f"Could not copy server file '{source}' into the backup snapshot: {e}") from e
        staged.append(target)
        if job is not None and i % 100 == 0:
            job["progress"] = i / max(len(files), 1)
    return staged, skipped


def _prune_snapshot(snapshot, keep):
    keep = {os.path.normcase(path) for path in keep}
    for directory, dirs, files in os.walk(snapshot, topdown=False):
        for name in files:
            path = os.path.join(directory, name)
            if os.path.normcase(path) not in keep:
                os.remove(path)
        for name in dirs:
            with contextlib.suppress(OSError):  # only empty folders are removed
                os.rmdir(os.path.join(directory, name))


def _flush_world():
    mark = SERVER.seq
    SERVER.send("save-all flush", echo=False)
    deadline = time.time() + 600
    while SERVER.running() and not any("Saved the" in line for _, line in SERVER.lines_since(mark)):
        if time.time() > deadline:
            raise ApiError("The server did not confirm the world save, so no backup was made")
        time.sleep(0.5)


def _take_snapshot(directory, backup_type, job=None):
    """Two passes: the slow one with saving on, then a short one with saving paused."""
    snapshot = os.path.join(BACKUP_DIR, SNAPSHOT_DIR, backup_type)
    os.makedirs(snapshot, exist_ok=True)
    files = backup_files(directory, backup_type)
    total = needed = 0
    for path in files:
        with contextlib.suppress(OSError):
            size = os.path.getsize(path)
            total += size
            if not os.path.exists(os.path.join(snapshot, os.path.relpath(path, directory))):
                needed += size
    free = shutil.disk_usage(BACKUP_DIR).free
    if needed + total > free:  # worst case: the new snapshot files plus an archive as big as the server
        raise ApiError(f"Not enough disk space for a backup: up to {(needed + total) / 1e9:.0f} GB "
                       f"is needed and {free / 1e9:.0f} GB is free")
    with _background_priority():
        if job is not None:
            job["message"] = "Copying changed files (server keeps saving)"
        _sync_snapshot(files, directory, snapshot, job)
    frozen = False
    try:
        if SERVER.running():
            SERVER.send("save-off", echo=False)
            frozen = True
            _flush_world()
        if job is not None:
            job["message"] = "Final copy (autosave paused briefly)"
        started = time.time()
        staged, skipped = _sync_snapshot(backup_files(directory, backup_type), directory, snapshot)
        paused = time.time() - started
    finally:
        if frozen and SERVER.running():
            SERVER.send("save-on", echo=False)
    SERVER.add(f"[panel] Backup snapshot taken; final copy took {paused:.0f}s")
    _prune_snapshot(snapshot, staged)
    return snapshot, staged, skipped


# ---------------------------------------------------------------- status tracker
AUTOMATIC_LABELS = ("auto", "task", "restart")
_STEPS = ("Copying", "Final copy", "Compressing", "Verifying")
_current = {}


def _status_path():
    return os.path.join(BACKUP_DIR, ".status.json")


def _last_automatic():
    try:
        with open(_status_path(), encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return None


def _save_automatic(record):
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        atomic_write_json(_status_path(), record)
    except OSError as e:
        SERVER.add(f"[panel] Could not save the backup status: {e}")


class _Tracked(dict):
    """Stands in for the job, so scheduled backups report progress too."""

    def __init__(self, job):
        super().__init__()
        self.job = job

    def __setitem__(self, key, value):
        if self.job is not None:
            self.job[key] = value
        if key == "message":
            _current["step"] = next((i for i, word in enumerate(_STEPS) if value.startswith(word)),
                                    _current.get("step"))
            _current["progress"] = 0
        _current[key] = value


def backup_status():
    cfg = load_cfg()
    upcoming = None
    if cfg.get("backup_enabled"):
        moment = next_time([cfg.get("backup_time", "04:30")])
        upcoming = int(moment.timestamp()) if moment else None
    current = dict(_current) if _current.get("directory") == BACKUP_DIR else None
    return {"current": current, "last_automatic": _last_automatic(), "next_automatic": upcoming}


def make_backup(label="manual", job=None, backup_type="full"):
    """Run a backup and record how it goes for the tracker."""
    automatic = label in AUTOMATIC_LABELS
    record = {"directory": BACKUP_DIR, "label": label, "type": backup_type, "state": "running",
              "step": None, "progress": 0, "message": "Starting", "started": int(time.time())}
    if not BACKUP_LOCK.acquire(blocking=False):
        if automatic:
            _save_automatic(dict(record, state="failed", finished=record["started"],
                                 message="Skipped: another backup or restore was running"))
        raise ApiError("A backup is already running", 409)
    _current.clear()
    _current.update(record)
    progress = None
    try:
        progress = start_backup_progress(_current)
        result = _run_backup(label, _Tracked(job), backup_type)
        _current.update(state="success", message=result, progress=1)
        return result
    except Exception as e:
        _current.update(state="failed", message=str(e))
        raise
    finally:
        _current["finished"] = int(time.time())
        if automatic:
            _save_automatic(dict(_current))
        if progress:
            progress.finish(_current)
        BACKUP_LOCK.release()


def _run_backup(label, job, backup_type):
    SNAPSHOT_READY.clear()
    tmp = None
    try:
        if backup_type not in BACKUP_TYPES:
            raise ApiError("Choose a full, world-only or configuration-only backup")
        if not re.fullmatch(r"[\w-]{1,32}", str(label)):
            raise ApiError("Invalid backup label")
        cfg = load_cfg()
        d = server_dir()
        if not os.path.isdir(d):
            raise ApiError("The server folder does not exist yet")
        try:
            os.makedirs(BACKUP_DIR, exist_ok=True)
        except OSError as e:
            raise ApiError(f"Could not create backup folder '{BACKUP_DIR}': {e}") from e
        source, locked = d, []
        if SERVER.running() and backup_type in ("full", "world"):
            source, files, locked = _take_snapshot(d, backup_type, job)
            SNAPSHOT_READY.set()
        else:
            files = backup_files(d, backup_type)
        if not files:
            raise ApiError("There are no files in this backup type")
        name = f"backup-{time.strftime('%Y%m%d-%H%M%S')}-{label}-{backup_type}-{uuid.uuid4().hex[:6]}.zip"
        tmp = os.path.join(BACKUP_DIR, name + ".part")
        method = zipfile.ZIP_DEFLATED if cfg.get("backup_compression", True) else zipfile.ZIP_STORED
        level = int(cfg.get("backup_compression_level", 6))
        try:
            skipped = list(locked)
            total_files = len(files) + len(locked)
            if job is not None:
                job["message"] = "Compressing the backup"
            with _background_priority(), zipfile.ZipFile(tmp, "w", method, compresslevel=level if method == zipfile.ZIP_DEFLATED else None) as zf:
                for i, fp in enumerate(files):
                    if _backup_locked(fp):
                        skipped.append(os.path.relpath(fp, source))
                        continue
                    try:
                        zf.write(fp, os.path.relpath(fp, source),
                                 zipfile.ZIP_STORED if fp.lower().endswith(STORED_EXTENSIONS) else method)
                    except OSError as e:
                        error_path = os.path.normcase(os.path.abspath(e.filename)) if e.filename else ""
                        source_path = os.path.normcase(os.path.abspath(fp))
                        if error_path == source_path:
                            message = f"Could not read server file '{fp}' while creating the backup: {e}"
                            if isinstance(e, PermissionError):
                                message += (" The file is locked by another program or owned by a different user. "
                                            "Run the panel as the same user that owns the server files, or fix the file's permissions.")
                        else:
                            message = f"Could not add server file '{fp}' to backup archive '{tmp}': {e}"
                        raise ApiError(message) from e
                    if job is not None and i % 25 == 0:
                        job["progress"] = i / max(len(files), 1)
                zf.comment = json.dumps({"version": 1, "type": backup_type, "label": label,
                                         "created": int(time.time()), "file_count": total_files - len(skipped),
                                         "verified": True}).encode("utf-8")
            if skipped:
                SERVER.add(f"[panel] Backup skipped {len(skipped)} file(s) locked by another program: "
                           + ", ".join(skipped[:5]) + (" ..." if len(skipped) > 5 else ""))
        except PermissionError as e:
            raise ApiError(
                f"Permission denied writing backup archive '{tmp}'. Check write access to '{BACKUP_DIR}'."
            ) from e
        except OSError as e:
            raise ApiError(f"Could not write backup archive '{tmp}': {e}") from e
        try:
            if job is not None:
                job["message"] = "Verifying the backup"
            with _background_priority():
                verify_backup(tmp, job)
        except OSError as e:
            raise ApiError(f"Could not verify backup archive '{tmp}': {e}") from e
        target = os.path.join(BACKUP_DIR, name)
        try:
            os.replace(tmp, target)
        except OSError as e:
            raise ApiError(f"Could not finalize backup at '{target}': {e}") from e
        keep = max(1, int(cfg.get("backup_keep", 7) or 7))
        auto = [b for b in list_backups()
                if re.search(r"-(auto|restart|task)-(full|world|config)-", b["name"]) or
                re.search(r"-(auto|restart|task)\.zip$", b["name"])]
        for b in auto[keep:]:
            try:
                os.remove(os.path.join(BACKUP_DIR, b["name"]))
            except OSError as e:
                SERVER.add(f"[panel] Could not remove expired backup {b['name']}: {e}")
        size = os.path.getsize(os.path.join(BACKUP_DIR, name))
        notify("backup", f"💾 {backup_type.title()} backup saved and verified: {name} ({size} bytes)"
               + (f", {len(skipped)} locked file(s) skipped" if skipped else ""))
        return f"Backup saved and verified: {name}"
    except Exception as e:
        notify("backup_failure", f"⚠️ Backup failed: {e}")
        raise
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError as e:
                SERVER.add(f"[panel] Could not remove incomplete backup {tmp}: {e}")
        SNAPSHOT_READY.clear()


