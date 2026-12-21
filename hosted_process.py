"""Panel side of server_host.py. Behaves like the subprocess.Popen object the panel used before."""
import hashlib, json, os, socket, subprocess, sys, threading, time

BASE = os.path.dirname(os.path.abspath(__file__))


def state_path(directory):
    key = hashlib.sha256(os.path.normcase(os.path.realpath(directory)).encode()).hexdigest()[:12]
    return os.path.join(BASE, f"panel_host_{key}.json")


class HostedProcess:
    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        self.sock = socket.create_connection(("127.0.0.1", state["port"]), timeout=5)
        self.sock.sendall((state["token"] + "\n").encode())
        self.reader = self.sock.makefile("r", encoding="utf-8")
        hello = json.loads(self.reader.readline())
        self.sock.settimeout(None)
        self.pid, self.started, self.ready = hello["pid"], hello["started"], hello["ready"]
        self.version, self.players, self.history = hello["version"], hello["players"], hello["history"]
        self.returncode, self.detached, self.pending = None, False, []
        self._exited = threading.Event()
        self.stdin, self.stdout = self, self._lines()

    def write(self, text):
        self.sock.sendall(text.encode("utf-8"))

    def flush(self):
        pass

    def _lines(self):
        code = -1
        try:
            yield from self.pending
            for raw in self.reader:
                message = json.loads(raw)
                if "exit" in message:
                    code = message["exit"]
                    break
                yield message["l"]
        except (OSError, ValueError):
            pass
        while self.detached:  # another panel process has taken over
            time.sleep(60)
        self.returncode = code
        self._exited.set()

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if not self._exited.wait(timeout):
            raise subprocess.TimeoutExpired("minecraft", timeout)
        return self.returncode

    def kill(self):
        import signal
        os.kill(self.pid, getattr(signal, "SIGKILL", signal.SIGTERM))

    terminate = kill


def attach(directory):
    """The running server for this folder, or None."""
    try:
        return HostedProcess(state_path(directory))
    except (OSError, ValueError, KeyError):
        return None


def launch(cmd, directory, patterns):
    path = state_path(directory)
    if os.path.exists(path):
        os.remove(path)
    with open(path + ".start", "w", encoding="utf-8") as f:
        json.dump(dict(patterns, cmd=cmd, cwd=directory, state=path), f)
    detach = {"creationflags": 0x08000000 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    host = subprocess.Popen([sys.executable, os.path.join(BASE, "server_host.py"), path + ".start"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detach)
    deadline = time.time() + 15
    while time.time() < deadline:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                error = json.load(f).get("error")
            if error:
                os.remove(path)
                raise OSError(error)
            process = HostedProcess(path)
            process.pending = process.history  # output from before we connected still has to be processed
            return process
        if host.poll() is not None:
            break
        time.sleep(0.1)
    host.kill()
    raise OSError("The server host process did not start")
