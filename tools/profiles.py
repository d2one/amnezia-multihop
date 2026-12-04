"""Generate one independent deployment, including both generations of client profiles."""
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile


def keypair():
    private = subprocess.check_output(["openssl", "genpkey", "-algorithm", "X25519", "-outform", "DER"])
    public = subprocess.check_output(["openssl", "pkey", "-inform", "DER", "-pubout", "-outform", "DER"], input=private)
    return tuple(base64.b64encode(k[-32:]).decode() for k in (private, public))


def shared():
    return base64.b64encode(secrets.token_bytes(32)).decode()


def parameters(v3):
    if not v3:
        fields = "Jc = 6\nJmin = 10\nJmax = 50\nS1 = 67\nS2 = 53\nS3 = 18\nS4 = 10\n"
        for i in range(1, 5):
            n = i * 700_000_000 + secrets.randbelow(100_000_000)
            fields += f"H{i} = {n}-{n + 10_000_000}\n"
        return fields
    return f"""Jc = 3
Jmin = 10
Jmax = 30
S1 = 12
S2 = 12
S3 = 12
S4 = 12
H1 = 1
H2 = 2
H3 = 3
H4 = 4
HeaderProtectionKey = {shared()}
ContentPaddingAddition = 10-100
RekeyAfterTime = 100-120
RekeyTimeout = 3-7
RejectAfterTime = 150-180
KeepaliveTimeout = 5-15
MaxHandshakeAttempts = 15-20
RandomTrailers = on
DisableCookies = on
I1 = <r 2><b 0x858000010001000000000669636c6f756403636f6d0000010001c00c000100010000105a00044d583737>
"""


def interface(key, settings, params):
    return f"[Interface]\nPrivateKey = {key}\n{settings}{params}"


def peer(public, psk, allowed, endpoint=None, keepalive="25-35"):
    cfg = f"\n[Peer]\nPublicKey = {public}\nPresharedKey = {psk}\nAllowedIPs = {allowed}\n"
    if endpoint:
        cfg += f"Endpoint = {endpoint}\nPersistentKeepalive = {keepalive}\n"
    return cfg


def generate(site, folder):
    dest = folder / "private"
    # The caller locks the site. Publish the entire set only once all profiles exist.
    if dest.exists():
        verify_bundle(site, folder)
        return
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        out = Path(temp) / "private"
        for role in ("entry", "exit", "clients"):
            (out / role).mkdir(mode=0o700, parents=True)
        ports = site["ports"]
        entry, exit_ip = (site[r]["ip"] for r in ("entry", "exit"))
        for kind, iface, subnet in (("app", "awgapp", "10.79.0."), ("router", "awgin", "10.77.0.")):
            key, pub = keypair()
            params = parameters(kind == "app")
            cfg = interface(key, f"ListenPort = {ports[kind]}\n", params)
            for i, name in enumerate(site["clients"][kind], 2):
                ck, cp = keypair()
                psk = shared()
                address = f"{subnet}{i}/32"
                cfg += peer(cp, psk, address)
                allowed = "0.0.0.0/0, ::/0" if kind == "app" else "0.0.0.0/0"
                settings = f"Address = {address}\nDNS = 1.1.1.1, 1.0.0.1\nMTU = 1280\n"
                profile = interface(ck, settings, params) + peer(
                    pub, psk, allowed, f"{entry}:{ports[kind]}", "25-35" if kind == "app" else "25")
                (out / "clients" / f"{name}.conf").write_text(profile)
            (out / "entry" / f"{iface}.conf").write_text(cfg)
        ek, ep = keypair()
        xk, xp = keypair()
        params, psk = parameters(True), shared()
        (out / "entry/awglink.conf").write_text(
            interface(ek, f"ListenPort = {ports['link']}\n", params) +
            peer(xp, psk, "0.0.0.0/0", f"{exit_ip}:{ports['primary']}"))
        (out / "exit/awgexit.conf").write_text(
            interface(xk, f"ListenPort = {ports['primary']}\n", params) +
            peer(ep, psk, "10.80.0.2/32, 10.77.0.0/24, 10.79.0.0/24", f"{entry}:{ports['link']}"))
        (out / "site.json").write_text(json.dumps(identity(site), sort_keys=True))
        (out / "install-id").write_text(secrets.token_hex(16) + "\n")
        os.rename(out, dest)


def identity(site):
    return {**site, "entry": site["entry"]["ip"], "exit": site["exit"]["ip"]}


def verify_bundle(site, folder):
    path = folder / "private"
    if not path.is_dir():
        raise ValueError("Сначала выполните generate для этой площадки.")
    if json.loads((path / "site.json").read_text()) != identity(site):
        raise ValueError("Настройки расходятся с созданными ключами. Для новой установки используйте отдельную площадку.")
    files = [path / f"entry/{i}.conf" for i in ("awglink", "awgin", "awgapp")] + [path / "exit/awgexit.conf"]
    files += [path / "clients" / (name + ".conf") for group in site["clients"].values() for name in group]
    for f in files:
        if not f.is_file() or f.stat().st_size == 0:
            raise ValueError(f"Восстановите файл из копии площадки: {f.name}")
