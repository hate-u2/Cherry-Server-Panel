#!/usr/bin/env python3
"""Cherry Server Panel updater: pulls the newest panel from your GitHub repository.

Set your repository on the one line in github_repo.txt. Run "python update.py" (or update.bat),
or press "Update now" in the panel's Settings. Only panel program files are written.
Your server folder, worlds, backups, settings and password are never touched or deleted."""
import io, json, os, re, sys, time, urllib.error, urllib.request, zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
REPO_FILE = os.path.join(BASE, "github_repo.txt")
STATE_FILE = os.path.join(BASE, "panel_update.json")
OLD_DIR = os.path.join(BASE, "panel-backups")
# Only these are ever written. Anything else in the repository is ignored.
ROOT_FILES = re.compile(r"^([\w\-]+\.(py|bat|sh|md|txt)|LICENSE|\.gitignore|\.gitattributes)$")
STATIC_FILES = re.compile(r"^static/[\w\-./]+$")
REQUIRED = ("panel.py", "update.py", "static/index.html")


class UpdateError(Exception):
    pass


def repo():
    """(owner, name, branch) from the first real line of github_repo.txt."""
    try:
        with open(REPO_FILE, encoding="utf-8-sig") as f:
            line = next((x.strip() for x in f if x.strip() and not x.startswith("#")), "")
    except OSError:
        line = ""
    if not line or "YOUR-NAME" in line:
        raise UpdateError("Put your GitHub repository on the one line in github_repo.txt")
    m = re.fullmatch(r"(?:https?://github\.com/|git@github\.com:)?([\w\-.]+)/([\w\-.]+?)(?:\.git)?(?:/tree/([\w\-./]+?))?/?", line)
    if not m:
        raise UpdateError("github_repo.txt should look like https://github.com/name/repository")
    return m.group(1), m.group(2), m.group(3) or "HEAD"


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "cherry-server-panel", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (404, 422):
            raise UpdateError("GitHub could not find that repository or branch (it must be public and not empty)")
        if e.code in (403, 429):
            raise UpdateError("GitHub is rate limiting this PC. Try again in an hour.")
        raise UpdateError(f"GitHub answered with HTTP {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError(f"Could not reach GitHub: {getattr(e, 'reason', e)}")


def installed():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f).get("sha", "")
    except (OSError, ValueError):
        return ""


def check():
    owner, name, ref = repo()
    c = json.loads(fetch(f"https://api.github.com/repos/{owner}/{name}/commits/{ref}"))
    return {"repo": f"{owner}/{name}", "sha": c["sha"], "message": c["commit"]["message"].split("\n")[0],
            "available": c["sha"] != installed()}


def read_package(data):
    """{relative path: bytes} of the panel files in a GitHub zip."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = z.namelist()
        # the panel may sit at the top of the repository or in a sub-folder
        roots = [n[:-len("panel.py")] for n in names
                 if n.split("/")[-1] == "panel.py" and n[:-len("panel.py")] + "static/index.html" in names]
        if not roots:
            raise UpdateError("That repository doesn't contain the panel (panel.py and static/index.html)")
        root = min(roots, key=len)
        files = {}
        for n in names:
            rel = n[len(root):] if n.startswith(root) else ""
            if not rel or n.endswith("/") or ".." in rel.split("/"):
                continue
            if ROOT_FILES.match(rel) or STATIC_FILES.match(rel):
                files[rel] = z.read(n)
    except zipfile.BadZipFile:
        raise UpdateError("The download from GitHub was damaged. Try again.")
    missing = [n for n in REQUIRED if n not in files]
    if missing:
        raise UpdateError("The repository is missing " + ", ".join(missing))
    for n, body in files.items():
        if n.endswith(".py"):
            try:
                compile(body, n, "exec")
            except (SyntaxError, ValueError) as e:
                raise UpdateError(f"{n} in the repository has an error, so nothing was changed: {e}")
    return files


def read_file(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_file(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "wb") as f:
        f.write(body)
    os.replace(path + ".new", path)


def install(files, server_dir=None):
    """Write the changed files, keeping the old copies. Restores them if anything fails."""
    server = os.path.realpath(server_dir) if server_dir else ""
    base = os.path.realpath(BASE)
    changed = {}
    for rel, body in files.items():
        dest = os.path.realpath(os.path.join(base, rel))
        if not dest.startswith(base + os.sep):
            continue
        # never write into the Minecraft server folder
        if server.startswith(base + os.sep) and (dest == server or dest.startswith(server + os.sep)):
            continue
        if rel == "github_repo.txt":
            try:
                repo()
                continue  # keep your own repository setting
            except UpdateError:
                pass
        old = read_file(dest)
        if old != body:
            changed[rel] = (dest, old, body)
    if not changed:
        return [], ""
    keep = os.path.join(OLD_DIR, time.strftime("%Y%m%d-%H%M%S"))
    done = []
    try:
        for rel, (dest, old, body) in changed.items():
            if old is not None:
                write_file(os.path.join(keep, rel), old)
        for rel, (dest, old, body) in changed.items():
            write_file(dest, body)
            done.append(rel)
    except OSError as e:
        for rel in done:
            dest, old, _ = changed[rel]
            if old is None:
                os.remove(dest)
            else:
                write_file(dest, old)
        raise UpdateError(f"Could not write the new files, so the old version was restored: {e}")
    return sorted(changed), keep


def apply(server_dir=None):
    info = check()
    owner, name, _ = repo()
    files = read_package(fetch(f"https://api.github.com/repos/{owner}/{name}/zipball/{info['sha']}"))
    changed, keep = install(files, server_dir)
    write_file(STATE_FILE, json.dumps({"sha": info["sha"], "repo": info["repo"]}).encode())
    return {"changed": changed, "backup": keep, "sha": info["sha"]}


def configured_server_dir():
    try:
        with open(os.path.join(BASE, "panel_config.json"), encoding="utf-8") as f:
            d = json.load(f).get("server_dir", "server")
    except (OSError, ValueError):
        d = "server"
    return d if os.path.isabs(d) else os.path.join(BASE, d)


if __name__ == "__main__":
    print("Cherry Server Panel updater")
    print("Close the panel first (this also stops your Minecraft server safely).\n")
    try:
        result = apply(configured_server_dir())
    except UpdateError as e:
        print("Not updated:", e)
        sys.exit(1)
    if result["changed"]:
        print("Updated:", ", ".join(result["changed"]))
        if result["backup"]:
            print("Previous versions saved in", result["backup"])
        print("\nStart the panel again with start.bat or start.sh.")
    else:
        print("You already have the newest version.")
