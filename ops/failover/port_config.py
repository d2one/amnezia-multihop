import json
import os
import re
import tempfile
from pathlib import Path

SETTINGS = json.loads(Path(__file__).with_name("site.json").read_text())
EXIT_IP = SETTINGS["exit_ip"]
PORTS = (SETTINGS["primary"], SETTINGS["reserve"])
ROOT = Path("/opt/amnezia-multihop-v3")


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = tmp.name
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def config_port(role, new=None):
    if role == "entry":
        name, prefix = "awglink.conf", rb"Endpoint\s*=\s*" + re.escape(EXIT_IP.encode()) + b":"
    else:
        name, prefix = "awgexit.conf", rb"ListenPort\s*=\s*"
    path = ROOT / name
    data = path.read_bytes()
    matches = list(re.finditer(rb"^" + prefix + rb"(\d+)[ \t]*\r?$", data, re.M))
    if len(matches) != 1 or int(matches[0][1]) not in PORTS:
        raise RuntimeError("unexpected " + role + " port configuration")
    m = matches[0]
    if new is not None and new != int(m[1]):
        if new not in PORTS:
            raise ValueError("unexpected port")
        atomic_write(path, data[:m.start(1)] + str(new).encode() + data[m.end(1):])
    return int(m[1])
