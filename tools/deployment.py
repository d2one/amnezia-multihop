"""Install the two roles over verified SSH connections. Only public SSH keys cross between hosts."""
import io
import json
import os
import re
import shlex
import subprocess
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10",
       "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]
ADMIN = "ssh -F /etc/vpn-failover/ssh_config -o BatchMode=yes -o ConnectTimeout=5 vpn-exit-admin "
HELPER = "/usr/local/lib/vpn-port-failover/exit.py"


def remote(site, role, command, data=None, capture=False):
    ssh_config = ["-F", os.environ["VPN_SSH_CONFIG"]] if os.environ.get("VPN_SSH_CONFIG") else []
    result = subprocess.run(SSH + ssh_config + [site[role]["ssh"], command], check=True, input=data,
                            stdout=subprocess.PIPE if capture else None)
    if capture:
        return result.stdout.decode().strip()


def upload(site, role, files, command):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        for name, value in files.items():
            raw = value.read_bytes() if isinstance(value, Path) else value
            item = tarfile.TarInfo(name)
            item.size, item.mode = len(raw), 0o600
            archive.addfile(item, io.BytesIO(raw))
    shell = """set -eu
umask 077
stage=$(mktemp -d /run/vpn-install.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
cd "$stage"
tar -xf -
""" + command
    remote(site, role, shell, buf.getvalue())


def env(site):
    ports = site["ports"]
    return (f"ENTRY_IP={site['entry']['ip']}\nEXIT_IP={site['exit']['ip']}\n"
            f"APP_PORT={ports['app']}\nROUTER_PORT={ports['router']}\nLINK_PORT={ports['link']}\n").encode()


def preflight(site, folder):
    install = (folder / "private/install-id").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{32}", install):
        raise ValueError("Invalid installation ID")
    ids = []
    for role in ("entry", "exit"):
        ip = site[role]["ip"]
        owned = ("/etc/vpn-failover /etc/systemd/system/vpn-port-failover.timer "
                 "/etc/systemd/system/vpn-port-failover.service /etc/ssh/sshd_config.d/70-vpn-exit-tunnel.conf "
                 "/var/lib/vpn-port-failover" if role == "entry" else
                 "/etc/vpn-admin-tunnel /etc/vpn-port-alert /etc/systemd/system/vpn-exit-admin-tunnel.service")
        cmd = f"""set -eu
need() {{ "$@" || {{ echo "Preflight {role}: failed: $*" >&2; exit 1; }}; }}
need test "$(id -u)" = 0
[ "$(uname -m)" = x86_64 ] || {{ echo 'The pinned image requires a native x86-64 Linux guest.' >&2; exit 1; }}
need test -d /run/systemd/system
need test -c /dev/net/tun
for cmd in docker python3 ip ss ssh ssh-keygen flock systemctl; do need command -v "$cmd" >/dev/null; done
need python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'
test -s /etc/ssh/ssh_host_ed25519_key.pub
docker info >/dev/null
ip -o -4 addr show | awk '{{print $4}}' | cut -d/ -f1 | grep -Fxq {ip} || {{ echo 'Configured IPv4 is missing on {role}' >&2; exit 1; }}
root=/opt/amnezia-multihop-v3
if [ -e "$root" ]; then
    [ "$(cat "$root/.installation" 2>/dev/null)" = {install} ] || {{ echo 'Unmanaged or different VPN installation' >&2; exit 1; }}
else
    for p in /usr/local/lib/vpn-port-failover {owned}; do
        [ ! -e "$p" ] || {{ echo "Existing unmanaged path: $p" >&2; exit 1; }}
    done
    if docker inspect amnezia-multihop-v3-{role} >/dev/null 2>&1; then echo 'Container name in use' >&2; exit 1; fi
"""
        if role == "entry":
            cmd += """    if docker network inspect amnezia-v3 >/dev/null 2>&1 || id vpn-exit-tunnel >/dev/null 2>&1; then
        echo 'Entry network or service account already in use' >&2; exit 1
    fi
    if ss -H -ltn 'sport = :22068' | grep -q .; then echo 'Port 22068 already in use' >&2; exit 1; fi
"""
        ids.append(remote(site, role, cmd + "fi\ncat /etc/machine-id", capture=True))
    if not all(re.fullmatch(r"[0-9a-f]{32}", x) for x in ids) or ids[0] == ids[1]:
        raise ValueError("Expected distinct Linux machine IDs on entry and exit")


def deploy(site, folder):
    preflight(site, folder)
    config = json.dumps({"exit_ip": site["exit"]["ip"], "primary": site["ports"]["primary"],
                         "reserve": site["ports"]["reserve"]}).encode()
    common = {"install-id": folder / "private/install-id", "site.env": env(site), "site.json": config,
              "Dockerfile": ROOT / "runtime/Dockerfile", "install.sh": ROOT / "ops/install-node.sh",
              "port_config.py": ROOT / "ops/failover/port_config.py"}
    keys = {}
    for role in ("entry", "exit"):
        print(f"Installing {role} on {site[role]['ssh']}", flush=True)
        files = {**common, "start.sh": ROOT / f"runtime/{role}-start.sh",
                 f"{role}.py": ROOT / f"ops/failover/{role}.py"}
        confs = ("awgin", "awgapp", "awglink") if role == "entry" else ("awgexit",)
        for iface in confs:
            files[iface + ".conf"] = folder / f"private/{role}/{iface}.conf"
        units = ("failover/vpn-port-failover.service", "failover/vpn-port-failover.timer") if role == "entry" else (
            "admin/vpn-exit-admin-tunnel.service",)
        for name in units:
            files[Path(name).name] = ROOT / "ops" / name
        upload(site, role, files, "sh install.sh " + role)
        keydir = "/etc/vpn-failover" if role == "entry" else "/etc/vpn-admin-tunnel"
        public = remote(site, role, f"cat {keydir}/id_ed25519.pub /etc/ssh/ssh_host_ed25519_key.pub", capture=True)
        lines = public.splitlines()
        if len(lines) != 2 or not all(re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+(?: .*?)?", x) for x in lines):
            raise ValueError("Unexpected public SSH key response")
        keys[role] = [(" ".join(line.split()[:2]) + "\n").encode() for line in lines]
    for role, other in (("entry", "exit"), ("exit", "entry")):
        files = {"site.env": env(site), "peer.pub": keys[other][0], "host.pub": keys[other][1],
                 "authorize.sh": ROOT / "ops/admin/authorize.sh"}
        if role == "entry":
            for name in ("sshd-tunnel.inc", "exit-ssh.inc"):
                files[name] = ROOT / "ops/admin" / name
        upload(site, role, files, "sh authorize.sh " + role)
    for attempt in range(10):
        try:
            remote(site, "entry", ADMIN + shlex.quote(HELPER + " status"), capture=True)
            break
        except subprocess.CalledProcessError:
            if attempt == 9:
                raise
            time.sleep(2)
    check(site, timer=False)
    remote(site, "entry", "systemctl enable --now vpn-port-failover.timer && systemctl start vpn-port-failover.service")
    remote(site, "entry", "systemctl is-active vpn-port-failover.timer")


def check(site, timer=True):
    ip = site["exit"]["ip"]
    status = remote(site, "entry", ADMIN + shlex.quote(HELPER + " status"), capture=True).split()
    if len(status) != 2 or status[0] != status[1] or int(status[0]) not in (site["ports"]["primary"], site["ports"]["reserve"]):
        raise ValueError("Exit port does not match persisted configuration")
    peer = remote(site, "entry", "docker exec amnezia-multihop-v3-entry awg show awglink endpoints | cut -f2", capture=True)
    addr, _, wire_port = peer.rpartition(":")
    if addr != ip or not wire_port.isdigit() or not 1 <= int(wire_port) <= 65535:
        raise ValueError("Unexpected interserver peer endpoint")
    print(f"Exit UDP {status[0]}, observed endpoint {peer}", flush=True)
    link = f"""set -eu
c=amnezia-multihop-v3-entry
docker exec "$c" ping -c 3 -W 3 10.80.0.1
for source in 10.77.0.1 10.79.0.1; do
    docker exec "$c" curl -4 --noproxy '*' --interface "$source" --max-time 12 -fsS https://1.1.1.1/cdn-cgi/trace | grep -Fx 'ip={site.get("egress_ip", ip)}'
done"""
    if timer:
        link += "\nsystemctl is-active vpn-port-failover.timer"
    remote(site, "entry", link)


def telegram(site, folder, code):
    if not re.fullmatch(r"[a-f0-9]{24}", code):
        raise ValueError("Expected a 24-character hexadecimal pairing code")
    file = folder / "telegram.token"
    token = file.read_bytes().strip()
    if not re.fullmatch(rb"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("Invalid Telegram token format")
    file.chmod(0o600)
    install = """set -eu
umask 077
cd /etc/vpn-port-alert
tmp=$(mktemp ./token.XXXXXXXX)
trap 'rm -f -- "$tmp"' EXIT
cat > "$tmp"
if [ -e token ]; then cmp -s token "$tmp"; else ln "$tmp" token; fi"""
    remote(site, "entry", ADMIN + shlex.quote(install), token)
    remote(site, "entry", ADMIN + shlex.quote(HELPER + " pair " + code))
    remote(site, "entry", ADMIN + shlex.quote(HELPER + " notify"), "VPN: уведомления о смене UDP-порта подключены.".encode())
