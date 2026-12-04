#!/usr/bin/python3
import fcntl
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from port_config import EXIT_IP, PORTS, atomic_write, config_port

STATE = Path("/var/lib/vpn-port-failover/state.json")
ENTRY = ["docker", "exec", "amnezia-multihop-v3-entry"]
EXIT = ["ssh", "-F", "/etc/vpn-failover/ssh_config", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5",
        "-o", "ServerAliveInterval=4", "-o", "ServerAliveCountMax=1", "-o", "LogLevel=ERROR",
        "vpn-exit-admin", "/usr/local/lib/vpn-port-failover/exit.py"]
COOLDOWN = 1800


def cmd(args, data=None, timeout=16):
    return subprocess.run(args, input=data, text=True, capture_output=True,
                          timeout=timeout, check=True).stdout.strip()


def save(state):
    atomic_write(STATE, json.dumps(state, ensure_ascii=False).encode())


def event(state, text, notify=True):
    print(text, flush=True)
    if notify:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        state.setdefault("notifications", []).append(f"VPN · {stamp}\n{text}")


def flush(state):
    queue = state.get("notifications", [])
    if queue and time.time() >= state.get("resend_after", 0):
        try:
            cmd(EXIT + ["notify"], queue[0])
        except (OSError, subprocess.SubprocessError):
            state["resend_after"] = time.time() + 120
            print("Telegram delivery pending", flush=True)
        else:
            queue.pop(0)
            state.pop("resend_after", None)
        save(state)


def healthy(source="awglink"):
    try:
        cmd(ENTRY + ["ping", "-I", source, "-c", "2", "-W", "2", "10.80.0.1"], timeout=7)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def endpoint():
    rows = cmd(ENTRY + ["awg", "show", "awglink", "endpoints"]).splitlines()
    if len(rows) != 1 or len(rows[0].split()) != 2:
        raise RuntimeError("expected one interserver peer")
    return rows[0].split()


def peer_at_exit():
    address, separator, port = endpoint()[1].rpartition(":")
    return address == EXIT_IP and separator == ":" and port.isdigit() and 0 < int(port) <= 65535


def apply(port):
    peer, _ = endpoint()
    cmd(EXIT + ["set", str(port)])
    cmd(ENTRY + ["awg", "set", "awglink", "peer", peer, "endpoint", f"{EXIT_IP}:{port}"])
    # The exit may be behind port-translating SNAT. Its packet refreshes the entry endpoint.
    # Rollback must also restore settings when the previous route is still unavailable.
    try:
        cmd(EXIT + ["probe"])
    except subprocess.SubprocessError:
        pass


def persist(port):
    cmd(EXIT + ["save", str(port)])
    config_port("entry", port)


def validated():
    for _ in range(3):
        if healthy() and healthy("10.77.0.1") and peer_at_exit():
            return True
        time.sleep(2)
    return False


def rollback(state):
    old = state["previous"]
    try:
        apply(old)
        persist(old)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        if not state.get("rollback_alerted"):
            event(state, f"Не удалось вернуть UDP {old}. Повторю восстановление через административный канал.")
            state["rollback_alerted"] = True
            save(state)
        raise
    available = healthy()
    result = "Туннель доступен." if available else "Туннель пока недоступен."
    event(state, f"Попытка смены порта не завершилась. Возвращены настройки UDP {old}. {result}")
    state.pop("previous")
    state.pop("rollback_alerted", None)
    state["failures"] = 0
    state["retry_after"] = time.time() + COOLDOWN
    save(state)


def switch(state, old, target, manual):
    # A recorded transaction always rolls back on the next invocation after an interruption.
    live, stored = map(int, cmd(EXIT + ["status"]).split())
    if (live, stored) != (old, old) or not peer_at_exit():
        raise RuntimeError("port settings differ between peers")
    state["previous"] = old
    save(state)
    try:
        apply(target)
        if not validated():
            raise RuntimeError("candidate failed traffic checks")
        persist(target)
        if cmd(EXIT + ["status"]) != f"{target} {target}" or config_port("entry") != target:
            raise RuntimeError("port persistence check failed")
    except Exception:
        rollback(state)
        raise

    state.pop("previous")
    state["failures"] = 0
    state.pop("retry_after", None)
    name = "резервный" if target == PORTS[1] else "основной"
    event(state, f"VPN перешёл на {name} UDP-порт {target} (был {old}). Трафик через туннель проверен.",
          notify=not manual)
    save(state)


def tick(state, target=None):
    if "previous" in state:
        rollback(state)
        return
    if target is None:
        if healthy():
            if state.get("failures", 0) or state.get("retry_after"):
                state["failures"] = 0
                state.pop("retry_after", None)
                save(state)
            return
        if time.time() < state.get("retry_after", 0):
            return
        state.pop("retry_after", None)
        state["failures"] = min(3, state.get("failures", 0) + 1)
        save(state)
        if state["failures"] < 3:
            return

    old = config_port("entry")
    manual = target is not None
    if target is None:
        target = next(port for port in PORTS if port != old)
    if target == old:
        raise ValueError("requested port already configured")
    try:
        switch(state, old, target, manual)
    except Exception:
        # A failed preflight has not touched either port.
        if "previous" not in state and not state.get("retry_after"):
            event(state, f"Смена UDP {old} → {target} не началась. Проверьте административный SSH-канал и порты узлов.")
            state["retry_after"] = time.time() + 300
            save(state)
        raise


def main(args):
    target = None
    if args:
        if len(args) != 2 or args[0] != "commission" or int(args[1]) not in PORTS:
            raise ValueError("expected commission PORT or no arguments")
        target = int(args[1])
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE.parent / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(STATE.read_text()) if STATE.exists() else {}
        try:
            tick(state, target)
        finally:
            flush(state)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as error:
        print(f"Failover check failed ({type(error).__name__})", file=sys.stderr)
        sys.exit(1)
