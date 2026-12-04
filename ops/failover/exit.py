#!/usr/bin/python3
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from port_config import PORTS, atomic_write, config_port

SECRETS = Path("/etc/vpn-port-alert")
AWG = ["docker", "exec", "amnezia-multihop-v3-exit", "awg"]


def telegram(method, body):
    token = (SECRETS / "token").read_text().strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("invalid Telegram token format")
    req = urllib.request.Request("https://api.telegram.org/bot" + token + "/" + method,
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Telegram HTTP {error.code}") from None
    if not result.get("ok"):
        raise RuntimeError("Telegram API rejected request")
    return result["result"]


def main(args):
    if args == ["status"]:
        active = subprocess.check_output(AWG + ["show", "awgexit", "listen-port"], text=True).strip()
        print(active, config_port("exit"))
    elif len(args) == 2 and args[0] in ("set", "save") and int(args[1]) in PORTS:
        if args[0] == "set":
            subprocess.run(AWG + ["set", "awgexit", "listen-port", args[1]], check=True, timeout=6)
        else:
            config_port("exit", int(args[1]))
    elif args == ["probe"]:
        # Initiate authenticated traffic so the entry learns the current NAT mapping.
        subprocess.run(["docker", "exec", "amnezia-multihop-v3-exit", "ping", "-I", "awgexit",
                        "-c", "2", "-W", "2", "10.80.0.2"], check=True, timeout=7)
    elif args == ["notify"]:
        chat = int((SECRETS / "chat").read_text())
        result = telegram("sendMessage", {"chat_id": chat, "text": sys.stdin.read(4000)})
        if result["chat"]["id"] != chat:
            raise RuntimeError("unexpected Telegram receipt")
        print(result["message_id"])
    elif len(args) == 2 and args[0] == "pair" and re.fullmatch(r"[0-9a-f]{24}", args[1]):
        updates = telegram("getUpdates", {"allowed_updates": ["message"], "limit": 100})
        for item in reversed(updates):
            msg = item.get("message", {})
            chat = msg.get("chat", {})
            if chat.get("type") == "private" and msg.get("text") == "/start " + args[1]:
                path = SECRETS / "chat"
                if path.exists() and int(path.read_text()) != chat["id"]:
                    raise ValueError("another chat is already paired")
                atomic_write(path, str(chat["id"]).encode())
                return
        raise ValueError("pairing message not found")
    else:
        raise ValueError("invalid command")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as error:
        # Keep URLs with bot credentials out of journal and command output.
        print(str(error) if isinstance(error, (ValueError, RuntimeError)) else type(error).__name__, file=sys.stderr)
        sys.exit(1)
