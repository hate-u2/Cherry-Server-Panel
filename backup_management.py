"""Backup Management service extracted from the panel composition root."""
import threading
from typing import TYPE_CHECKING

_OWN_EXPORTS = frozenset(('backup_files', 'backup_member_name', 'backup_world_dirs', 'list_backups', 'make_backup',))
__all__ = tuple(_OWN_EXPORTS)

if TYPE_CHECKING:
    from panel import *

def bind_runtime(namespace, preserve=None):
    """Refresh dependencies supplied by panel.py while keeping this module's implementation symbols local."""
    globals().update({name: value for name, value in namespace.items()
                     if not name.startswith("__") and name != preserve})


# ---------------------------------------------------------------- backups
BACKUP_LOCK = threading.Lock()
BACKUP_TYPES = ("full", "world", "config")
BACKUP_SKIP = ("logs", "cache", "crash-reports", "update-queue", ".cherry-server.lock")
CONFIG_EXTENSIONS = {".cfg", ".conf", ".ini", ".json", ".properties", ".toml", ".txt", ".yml", ".yaml"}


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
    all_files = list(iter_files(directory, skip=BACKUP_SKIP))
    if backup_type == "full":
        return all_files
    worlds = backup_world_dirs(directory)
    if backup_type == "world":
        files = [path for root in worlds for path in iter_files(root)]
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


def make_backup(label="manual", job=None, backup_type="full"):
    if not BACKUP_LOCK.acquire(blocking=False):
        raise ApiError("A backup is already running", 409)
    frozen = False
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
        os.makedirs(BACKUP_DIR, exist_ok=True)
        if SERVER.running() and backup_type in ("full", "world"):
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
        files = backup_files(d, backup_type)
        if not files:
            raise ApiError("There are no files in this backup type")
        name = f"backup-{time.strftime('%Y%m%d-%H%M%S')}-{label}-{backup_type}-{uuid.uuid4().hex[:6]}.zip"
        tmp = os.path.join(BACKUP_DIR, name + ".part")
        method = zipfile.ZIP_DEFLATED if cfg.get("backup_compression", True) else zipfile.ZIP_STORED
        level = int(cfg.get("backup_compression_level", 6))
        with zipfile.ZipFile(tmp, "w", method, compresslevel=level if method == zipfile.ZIP_DEFLATED else None) as zf:
            for i, fp in enumerate(files):
                zf.write(fp, os.path.relpath(fp, d))
                if job is not None and i % 25 == 0:
                    job["progress"] = i / max(len(files), 1)
            zf.comment = json.dumps({"version": 1, "type": backup_type, "label": label,
                                     "created": int(time.time()), "file_count": len(files),
                                     "verified": True}).encode("utf-8")
        verify_backup(tmp, job)
        os.replace(tmp, os.path.join(BACKUP_DIR, name))
        keep = int(cfg["backup_keep"])
        auto = [b for b in list_backups()
                if re.search(r"-(auto|restart|task)-(full|world|config)-", b["name"]) or
                re.search(r"-(auto|restart|task)\.zip$", b["name"])]
        for b in auto[keep:]:
            try:
                os.remove(os.path.join(BACKUP_DIR, b["name"]))
            except OSError as e:
                SERVER.add(f"[panel] Could not remove expired backup {b['name']}: {e}")
        size = os.path.getsize(os.path.join(BACKUP_DIR, name))
        notify("backup", f"💾 {backup_type.title()} backup saved and verified: {name} ({size} bytes)")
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
        if frozen:
            try:
                SERVER.send("save-on", echo=False)
            except ApiError:
                pass
        BACKUP_LOCK.release()


