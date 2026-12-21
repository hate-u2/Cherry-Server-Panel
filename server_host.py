"""Owns the Minecraft process so the panel can restart (to update) while the server keeps running.

The panel talks to it over a localhost socket protected by a random token."""
import collections, json, os, queue, re, secrets, socket, subprocess, sys, threading, time


def main(config_path):
    with open(config_path, encoding="utf-8") as f:
        cfg = json.load(f)
    os.remove(config_path)
    state_path = cfg["state"]
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    try:
        p = subprocess.Popen(cfg["cmd"], cwd=cfg["cwd"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
                             **({"creationflags": 0x08000000} if os.name == "nt" else {}))
    except OSError as e:
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump({"error": str(e)}, f)
        return
    token = secrets.token_hex(32)
    info = {"pid": p.pid, "started": time.time(), "ready": False, "version": "", "players": []}
    history, players = collections.deque(maxlen=4000), set()
    lock, client, delivered = threading.Lock(), [None], threading.Event()
    exit_code = []

    with open(state_path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"port": listener.getsockname()[1], "token": token}, f)
    os.replace(state_path + ".tmp", state_path)

    def sender(conn, q):
        try:
            while True:
                message = q.get()
                conn.sendall((json.dumps(message) + "\n").encode())
                if "exit" in message:
                    delivered.set()
                    return
        except OSError:
            pass

    def serve(conn):
        try:
            conn.settimeout(10)
            reader = conn.makefile("r", encoding="utf-8")
            if not secrets.compare_digest(reader.readline().strip(), token):
                conn.close()
                return
            conn.settimeout(None)
            q = queue.Queue()
            with lock:  # history and the live stream must not overlap or leave a gap
                q.put(dict(info, players=sorted(players), history=list(history)))
                if exit_code:
                    q.put({"exit": exit_code[0]})
                client[0] = q
            threading.Thread(target=sender, args=(conn, q), daemon=True).start()
            for command in reader:
                p.stdin.write(command)
                p.stdin.flush()
        except (OSError, ValueError):
            pass

    def accept():
        while True:
            conn, _ = listener.accept()
            threading.Thread(target=serve, args=(conn,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    for line in p.stdout:
        with lock:
            history.append(line)
            if re.search(cfg["done"], line):
                info["ready"] = True
            found = re.search(cfg["version"], line)
            if found:
                info["version"] = found.group(1)
            joined, left = re.search(cfg["join"], line), re.search(cfg["leave"], line)
            if joined:
                players.add(joined.group(1))
            if left:
                players.discard(left.group(1))
            if client[0]:
                client[0].put({"l": line})
    code = p.wait()
    with lock:
        exit_code.append(code)
        if client[0]:
            client[0].put({"exit": code})
    delivered.wait(600)  # give a restarting panel time to learn how the server ended
    try:
        os.remove(state_path)
    except OSError:
        pass


if __name__ == "__main__":
    main(sys.argv[1])
