"""Plugin Management service extracted from the panel composition root."""
import threading
from typing import TYPE_CHECKING

_OWN_EXPORTS = frozenset(('apply_queue', 'backup_plugin_before_update', 'base_name', 'clear_startup_transaction', 'commit_jar', 'discard', 'is_within_path', 'jar_id', 'jar_install', 'jar_versions', 'load_startup_transaction', 'mr_files', 'mr_install', 'mr_install_version', 'mr_pick', 'old_files', 'plugin_config_path', 'plugin_config_root', 'plugin_history_add', 'plugin_jar_details', 'plugin_state_load', 'plugin_state_path', 'plugin_state_save', 'queue_drop', 'queue_load', 'queue_root', 'queue_save', 'recover_startup_updates', 'reg_load', 'reg_save', 'save_startup_transaction', 'save_update_history', 'sha512_file', 'should_queue', 'startup_transaction_path', 'swap_jar', 'temp_jar_path', 'type_dir', 'update_history', 'validate_plugin_config', 'vkey',))
__all__ = tuple(_OWN_EXPORTS)

if TYPE_CHECKING:
    from panel import *

def bind_runtime(namespace, preserve=None):
    """Refresh dependencies supplied by panel.py while keeping this module's implementation symbols local."""
    globals().update({name: value for name, value in namespace.items()
                     if not name.startswith("__") and name != preserve})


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
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read installed plugin registry: {e}", 500)
    if not isinstance(data, dict):
        raise ApiError("Installed plugin registry has an invalid format", 500)
    return data


def reg_save(r):
    atomic_write_json(REG_PATH, r, indent=1)


_plugin_state_lock = threading.RLock()
PLUGIN_STATE_PATH = "plugin-management.json"


def plugin_state_path():
    return os.path.join(queue_root(), PLUGIN_STATE_PATH)


def plugin_state_load():
    path = plugin_state_path()
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {}
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read plugin management state: {e}", 500)
    if not isinstance(state, dict):
        raise ApiError("Plugin management state is invalid", 500)
    defaults = {"ignored_updates": [], "categories": {}, "collections": {}, "history": [], "config_history": {}}
    for key, default in defaults.items():
        if key not in state:
            state[key] = default
        if not isinstance(state[key], type(default)):
            raise ApiError(f"Plugin management state field '{key}' is invalid", 500)
    return state


def plugin_state_save(state):
    os.makedirs(queue_root(), exist_ok=True)
    path = plugin_state_path()
    atomic_write_json(path, state, indent=1)


def plugin_history_add(event, title, name, project_id="", old_version="", new_version=""):
    with _plugin_state_lock:
        state = plugin_state_load()
        state["history"].insert(0, {"event": event, "title": title, "name": name, "project_id": project_id,
                                    "old_version": old_version, "new_version": new_version, "created": int(time.time())})
        if len(state["history"]) > 500:
            state["history"] = state["history"][:500]
        plugin_state_save(state)


def is_within_path(parent, candidate):
    try:
        return os.path.commonpath((os.path.normcase(parent), os.path.normcase(candidate))) == os.path.normcase(parent)
    except ValueError:
        return False


def plugin_config_root(plugin_name):
    name = valid_name(str(plugin_name))
    directory = os.path.realpath(os.path.join(type_dir("plugin"), name))
    base = os.path.realpath(type_dir("plugin"))
    if not is_within_path(base, directory):
        raise ApiError("Invalid plugin configuration folder", 403)
    if not os.path.isdir(directory):
        raise ApiError("Plugin configuration folder not found", 404)
    return directory


def plugin_config_path(plugin_name, relative):
    root = plugin_config_root(plugin_name)
    relative = str(relative or "").replace("\\", "/").lstrip("/")
    if not relative or any(part in ("", ".", "..") for part in relative.split("/")):
        raise ApiError("Invalid configuration file path")
    if not relative.lower().endswith((".yml", ".yaml", ".json")):
        raise ApiError("Only YAML and JSON configuration files can be edited")
    path = os.path.realpath(os.path.join(root, *relative.split("/")))
    if not is_within_path(root, path):
        raise ApiError("Configuration path is outside the plugin folder", 403)
    return path


def validate_plugin_config(path, content):
    if len(content.encode("utf-8")) > 2 * 1024 * 1024:
        raise ApiError("Configuration files must be 2 MB or smaller", 413)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        def reject_constant(value):
            raise ValueError(f"Invalid constant {value}")
        try:
            json.loads(content, parse_constant=reject_constant)
        except ValueError as e:
            raise ApiError(f"Invalid JSON: {e}")
        return
    try:
        import yaml
    except ImportError:
        quote, stack = None, []
        for line_no, line in enumerate(content.splitlines(), 1):
            if "\t" in line[:len(line) - len(line.lstrip())]:
                raise ApiError(f"Invalid YAML: tabs are not allowed for indentation (line {line_no})")
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            for char in stripped:
                if quote:
                    if char == quote:
                        quote = None
                elif char in ("'", '"'):
                    quote = char
                elif char in "[{":
                    stack.append((char, line_no))
                elif char in "]}":
                    match = "[" if char == "]" else "{"
                    if not stack or stack[-1][0] != match:
                        raise ApiError(f"Invalid YAML bracket structure (line {line_no})")
                    stack.pop()
        if quote:
            raise ApiError("Invalid YAML: unclosed quoted string")
        if stack:
            raise ApiError(f"Invalid YAML: unclosed bracket (line {stack[-1][1]})")
        return
    try:
        yaml.safe_load(content)
    except yaml.YAMLError as e:
        raise ApiError(f"Invalid YAML: {e}")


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
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read the persistent plugin update queue: {e}", 500)
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise ApiError("Persistent plugin update queue has an invalid format", 500)
    return data


def queue_save(q):
    os.makedirs(queue_root(), exist_ok=True)
    path = os.path.join(queue_root(), "queue.json")
    atomic_write_json(path, q, indent=1)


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


def plugin_jar_details(path):
    try:
        with zipfile.ZipFile(path) as z:
            for name in ("paper-plugin.yml", "plugin.yml"):
                if name not in z.namelist():
                    continue
                text = z.read(name).decode("utf-8-sig", "replace")
                title = re.search(r"^name:[ \t]*['\"]?([^'\"#\r\n]+)", text, re.M)
                version = re.search(r"^version:[ \t]*['\"]?([^'\"#\r\n]+)", text, re.M)
                return (title.group(1).strip() if title else "",
                        version.group(1).strip() if version else "")
    except (OSError, zipfile.BadZipFile):
        pass
    return "", ""


def backup_plugin_before_update(path, name, title):
    c = load_cfg()
    if not c.get("plugin_backup_before_update", True):
        return ""
    plugin_dir = type_dir("plugin")
    root = os.path.realpath(plugin_dir)
    candidates = {os.path.basename(name), re.sub(r'[\\/:*?"<>|]', "_", title)}
    included = [path]
    for candidate in candidates:
        folder = os.path.realpath(os.path.join(plugin_dir, candidate))
        if os.path.isdir(folder) and os.path.commonpath((root, folder)) == root:
            included.extend(iter_files(folder))
        for ext in (".yml", ".yaml", ".json"):
            config = os.path.join(plugin_dir, candidate + ext)
            if os.path.isfile(config):
                included.append(config)
    included = sorted(set(included))
    backup_dir = os.path.join(queue_root(), "plugin-backups")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-") or "plugin"
    target = os.path.join(backup_dir, f"{stamp}-{base}-{uuid.uuid4().hex[:6]}.zip")
    tmp = target + ".part"
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in included:
                archive.write(item, os.path.relpath(item, server_dir()))
        os.replace(tmp, target)
    except Exception:
        discard(tmp)
        raise
    return target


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


_history_lock = threading.RLock()


def update_history():
    path = os.path.join(queue_root(), "history.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read plugin update history: {e}", 500)
    if not isinstance(data, list):
        raise ApiError("Plugin update history is invalid", 500)
    return data


def save_update_history(items):
    os.makedirs(queue_root(), exist_ok=True)
    path = os.path.join(queue_root(), "history.json")
    atomic_write_json(path, items, indent=1)


def startup_transaction_path():
    return os.path.join(queue_root(), "startup-transaction.json")


def save_startup_transaction(transaction):
    atomic_write_json(startup_transaction_path(), transaction)


def load_startup_transaction():
    try:
        with open(startup_transaction_path(), encoding="utf-8") as stream:
            transaction = json.load(stream)
    except FileNotFoundError:
        return {"ids": []}
    except (OSError, ValueError) as e:
        raise ApiError(f"Could not read the pending update transaction: {e}", 500)
    if (not isinstance(transaction, dict) or not isinstance(transaction.get("ids"), list) or
            any(not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{12}", ident)
                for ident in transaction["ids"])):
        raise ApiError("The pending update transaction has an invalid format", 500)
    return transaction


def clear_startup_transaction():
    try:
        os.remove(startup_transaction_path())
    except FileNotFoundError:
        return
    except OSError as e:
        raise ApiError(f"Could not clear the pending update transaction: {e}", 500)


def recover_startup_updates():
    transaction = load_startup_transaction()
    ids = list(dict.fromkeys(transaction["ids"]))
    if not ids:
        return
    for history_id in ids:
        with _history_lock:
            entry = next((item for item in update_history() if item.get("id") == history_id), None)
        if not entry or entry.get("type") not in QUEUE_TYPES or not entry.get("previous"):
            raise ApiError("A saved plugin version needed for automatic rollback is missing", 500)
        previous = entry["previous"][0]
        archive_root = os.path.realpath(os.path.join(queue_root(), "history", history_id))
        archive = os.path.realpath(os.path.join(queue_root(), previous.get("path", "")))
        try:
            inside_archive = os.path.commonpath((os.path.normcase(archive_root), os.path.normcase(archive))) == os.path.normcase(archive_root)
        except ValueError:
            inside_archive = False
        if not inside_archive or not os.path.isfile(archive):
            raise ApiError("A saved plugin version needed for automatic rollback is missing", 500)
        old_name = valid_name(str(previous.get("name", "")))
        if not old_name.lower().endswith(".jar"):
            raise ApiError("The saved plugin filename for automatic rollback is invalid", 500)
        typ, directory = entry["type"], type_dir(entry["type"])
        candidates = []
        project_id = entry.get("project_id")
        if project_id:
            with _reg_lock:
                registered = reg_load().get(typ, {})
            candidates = [base_name(name) for name, metadata in registered.items()
                          if metadata.get("project_id") == project_id and name == os.path.basename(name)]
        if not candidates and entry.get("ident") and os.path.isdir(directory):
            candidates = [name for name in os.listdir(directory)
                          if base_name(name).lower().endswith(".jar") and
                          jar_id(os.path.join(directory, name), typ) == entry["ident"]]
        if not candidates:
            current_name = str(entry.get("installed_name") or entry.get("name", ""))
            candidates = [current_name] if current_name == os.path.basename(current_name) else []
        current_names = [name for candidate in candidates for name in (candidate, candidate + ".disabled")
                         if os.path.isfile(os.path.join(directory, name))]
        if not current_names:
            raise ApiError("The currently installed plugin needed for automatic rollback was not found", 500)
        temporary = temp_jar_path()
        try:
            shutil.copy2(archive, temporary)
            metadata = previous.get("metadata") or {
                "title": entry.get("title", old_name), "version": previous.get("version", ""),
            }
            commit_jar(typ, temporary, old_name, current_names, metadata, mode="now")
        finally:
            discard(temporary)
        SERVER.add(f"[panel] Automatically restored {entry.get('title', old_name)} after startup failed.")
        log_event(logging.WARNING, "plugin_update_rolled_back",
                  history_id=history_id, plugin=entry.get("title", old_name))
        ids.remove(history_id)
        if ids:
            transaction["ids"] = ids
            save_startup_transaction(transaction)
        else:
            clear_startup_transaction()


def swap_jar(typ, src, name, olds, meta=None, transaction=None):
    """Move the old jar(s) aside into update-queue/previous and the new one in. Undoes itself on failure."""
    d = type_dir(typ)
    ident = jar_id(src, typ)
    os.makedirs(d, exist_ok=True)
    prev = os.path.join(queue_root(), "previous", typ)
    os.makedirs(prev, exist_ok=True)
    final = name + (".disabled" if olds and all(n.endswith(".disabled") for n in olds) else "")
    moved = []
    history_id = uuid.uuid4().hex[:12] if olds else ""
    history_dir = os.path.join(queue_root(), "history", history_id) if history_id else ""
    history_entry = None
    if olds:
        with _reg_lock:
            registry = reg_load().get(typ, {})
        archived = []
        os.makedirs(os.path.join(history_dir, "previous"), exist_ok=True)
        try:
            for old in olds:
                src_old = os.path.join(d, old)
                archive_rel = os.path.join("history", history_id, "previous", old).replace("\\", "/")
                temp_archive = os.path.join(history_dir, "previous", old + ".tmp")
                shutil.copy2(src_old, temp_archive)
                os.replace(temp_archive, os.path.join(history_dir, "previous", old))
                metadata = dict(registry.get(base_name(old), {}))
                version = metadata.get("version", "")
                if typ == "plugin" and not version:
                    old_title, version = plugin_jar_details(src_old)
                    metadata.setdefault("title", old_title)
                    metadata["version"] = version
                archived.append({"name": old, "path": archive_rel,
                                 "version": version,
                                 "metadata": metadata})
            jar_title, jar_version = plugin_jar_details(src) if typ == "plugin" else ("", "")
            history_entry = {
                "id": history_id, "type": typ, "name": name,
                "title": (meta or {}).get("title") or jar_title or name,
                "installed_name": final,
                "ident": ident, "project_id": (meta or {}).get("project_id", ""),
                "old_version": archived[0]["version"] if archived else "",
                "new_version": (meta or {}).get("version") or jar_version, "previous": archived,
                "created": int(time.time()),
            }
            with _history_lock:
                history = update_history()
                history.insert(0, history_entry)
                removed = history[200:]
                save_update_history(history[:200])
                if transaction is not None:
                    transaction["ids"].append(history_id)
                    save_startup_transaction(transaction)
            for old_entry in removed:
                old_id = str(old_entry.get("id", ""))
                if re.fullmatch(r"[a-f0-9]{12}", old_id):
                    shutil.rmtree(os.path.join(queue_root(), "history", old_id), ignore_errors=True)
        except Exception:
            if history_entry:
                with _history_lock:
                    save_update_history([x for x in update_history() if x.get("id") != history_id])
            shutil.rmtree(history_dir, ignore_errors=True)
            raise
    try:
        for n in olds:
            os.replace(os.path.join(d, n), os.path.join(prev, n))
            moved.append(n)
        os.replace(src, os.path.join(d, final))
    except OSError:
        for n in moved:
            os.replace(os.path.join(prev, n), os.path.join(d, n))
        if history_entry:
            with _history_lock:
                save_update_history([x for x in update_history() if x.get("id") != history_id])
            shutil.rmtree(history_dir, ignore_errors=True)
        if transaction is not None:
            transaction["ids"] = [ident for ident in transaction["ids"] if ident != history_id]
            if transaction["ids"]:
                save_startup_transaction(transaction)
            else:
                clear_startup_transaction()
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
        return history_id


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
    return mode == "queue" or (SERVER.running() and mode != "now" and load_cfg()["queue_mode"])


def _queue_jar(typ, src, name, ident, olds, meta, title, new_version, old_version):
    queue_drop(typ, olds + [name], ident)
    eid = uuid.uuid4().hex[:12]
    rel = f"{typ}/{eid}/{name}"
    dest = os.path.join(queue_root(), rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.replace(src, dest)
    q = queue_load()
    q.append({"id": eid, "type": typ, "name": name, "file": rel, "ident": ident,
              "replaces": olds, "meta": meta, "title": title, "new_version": new_version,
              "old_version": old_version, "added": int(time.time())})
    queue_save(q)
    SERVER.add(f"[panel] Queued for the next restart: {name}")
    return True


def commit_jar(typ, src, name, replaces=(), meta=None, mode=""):
    """Install a freshly downloaded or uploaded jar now, or hold it for the next restart. Returns True if queued."""
    with SERVER.lock:  # the server cannot start while we are deciding
        ident = jar_id(src, typ)
        olds = old_files(typ, name, ident, replaces, (meta or {}).get("project_id"))
        with _reg_lock:
            registered = reg_load().get(typ, {})
        old_version = next((registered.get(base_name(old), {}).get("version", "") for old in olds), "")
        title, new_version = (meta or {}).get("title", ""), (meta or {}).get("version", "")
        if typ == "plugin":
            jar_title, jar_version = plugin_jar_details(src)
            title = title or jar_title or name
            new_version = new_version or jar_version
            if not old_version and olds:
                old_version = plugin_jar_details(os.path.join(type_dir(typ), olds[0]))[1]
            if olds:
                existing = next((x for x in mr_files(typ) if base_name(x["name"]) == base_name(olds[0])), None)
                if existing:
                    backup_plugin_before_update(os.path.join(type_dir(typ), existing["name"]), existing["name"], title)
        if typ in QUEUE_TYPES and olds and should_queue(mode):
            return _queue_jar(typ, src, name, ident, olds, meta, title, new_version, old_version)
        try:
            swap_jar(typ, src, name, olds, meta)
        except ApiError as e:
            if (typ not in QUEUE_TYPES or not olds or e.code != 409 or mode == "now" or
                    not load_cfg()["queue_mode"]):
                raise
            return _queue_jar(typ, src, name, ident, olds, meta, title, new_version, old_version)
        queue_drop(typ, olds + [name], ident)
        if typ == "plugin":
            notify_plugin_change(not olds, title, old_version, new_version)
            plugin_history_add("update" if olds else "install", title, name, (meta or {}).get("project_id", ""), old_version, new_version)
        return False


def apply_queue():
    """Runs just before every server start: manual, scheduled, after a crash, or when the panel starts."""
    left = []
    q = queue_load()
    transaction = {"ids": [], "started": int(time.time())}
    for e in q:
        try:
            src = os.path.join(queue_root(), e["file"])
            if not os.path.isfile(src):
                SERVER.add(f"[panel] Queued file is missing, skipped: {e['name']}")
                continue
            olds = old_files(e["type"], e["name"], e["ident"], e["replaces"], (e["meta"] or {}).get("project_id"))
            swap_jar(e["type"], src, e["name"], olds, e["meta"], transaction)
            SERVER.add(f"[panel] Applied queued update: {e['name']}")
            if e["type"] == "plugin":
                notify_plugin_change(not e.get("replaces"), e.get("title", e["name"]),
                                     e.get("old_version", ""), e.get("new_version", ""))
                plugin_history_add("update" if e.get("replaces") else "install",
                                   e.get("title", e["name"]), e["name"],
                                   (e.get("meta") or {}).get("project_id", ""),
                                   e.get("old_version", ""), e.get("new_version", ""))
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
    if typ == "plugin":
        meta["dependencies"] = v.get("dependencies", [])
        meta["game_versions"] = v.get("game_versions", [])
        meta["loaders"] = v.get("loaders", [])
        try:
            project = http_json(f"{MR}/project/{v['project_id']}")
            meta.update({k: project[k] for k in ("slug", "description", "author", "source_url", "categories", "icon_url") if k in project})
            meta["title"] = project.get("title", title)
        except ApiError as e:
            SERVER.add(f"[panel] Plugin details unavailable for {title}: {e}")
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
    missing = []
    for dep in v.get("dependencies", []):
        if dep.get("dependency_type") != "required" or not dep.get("project_id") or dep["project_id"] in have:
            continue
        try:
            dv = http_json(f"{MR}/version/{dep['version_id']}") if dep.get("version_id") else mr_pick(dep["project_id"], loader, gv, ignore)
            if dv:
                dt = http_json(f"{MR}/project/{dep['project_id']}").get("title", "dependency")
                extra.append(mr_install_version(dv, typ, dt, mode=b.get("mode", ""))[0])
            else:
                missing.append(dep.get("project_id") or "unknown dependency")
        except ApiError:
            missing.append(dep.get("project_id") or "unknown dependency")
    name, queued = mr_install_version(v, typ, title, job, mode=b.get("mode", ""))
    message = (f"Queued {title} ({name}) for the next restart" if queued else f"Installed {title} ({name})")
    if extra:
        message += f" plus {len(extra)} required dependenc{'y' if len(extra) == 1 else 'ies'}"
    if missing:
        message += "; missing dependencies: " + ", ".join(missing)
    return message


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
                jar_title, jar_version = plugin_jar_details(p) if typ == "plugin" else ("", "")
                out.append({"name": n, "enabled": not n.endswith(".disabled"), "size": st.st_size, "mtime": int(st.st_mtime),
                            "title": m.get("title") or jar_title, "version": m.get("version") or jar_version, "project_id": m.get("project_id"),
                            "description": m.get("description", ""), "author": m.get("author", ""),
                            "source_url": m.get("source_url", ""), "icon_url": m.get("icon_url", ""),
                            "categories": m.get("categories", []), "dependencies": m.get("dependencies", []),
                            "game_versions": m.get("game_versions", []), "loaders": m.get("loaders", []),
                            "queued": queued.get(base)})
    return out


