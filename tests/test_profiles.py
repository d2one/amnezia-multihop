import base64
import configparser
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.profiles import generate, verify_bundle

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(path)
    return parser


def public(private):
    key = bytes.fromhex("302e020100300506032b656e04220420") + base64.b64decode(private)
    der = subprocess.check_output(["openssl", "pkey", "-inform", "DER", "-pubout", "-outform", "DER"], input=key)
    return base64.b64encode(der[-32:]).decode()


class Profiles(unittest.TestCase):
    def test_independent_bundle_is_reusable(self):
        site = json.loads((ROOT / "config/site.example.json").read_text())
        site["clients"] = {"app": ["phone"], "router": ["router"]}
        site["ports"].update(app=18001, router=18002, link=18003, primary=18004)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            generate(site, folder)
            private = folder / "private"
            files = {f: f.read_bytes() for f in private.rglob("*") if f.is_file()}
            generate(site, folder)
            self.assertEqual(files, {f: f.read_bytes() for f in files})
            for iface, client, port in (("awgapp", "phone", 18001), ("awgin", "router", 18002)):
                server = read(private / f"entry/{iface}.conf")
                device = read(private / f"clients/{client}.conf")
                self.assertEqual(server["Peer"]["PublicKey"], public(device["Interface"]["PrivateKey"]))
                self.assertEqual(device["Peer"]["PublicKey"], public(server["Interface"]["PrivateKey"]))
                self.assertEqual(server["Peer"]["PresharedKey"], device["Peer"]["PresharedKey"])
                self.assertEqual(server["Peer"]["AllowedIPs"], device["Interface"]["Address"])
                self.assertEqual(device["Peer"]["Endpoint"], f"{site['entry']['ip']}:{port}")
            link = read(private / "entry/awglink.conf")
            exit_cfg = read(private / "exit/awgexit.conf")
            self.assertEqual(link["Peer"]["PublicKey"], public(exit_cfg["Interface"]["PrivateKey"]))
            self.assertEqual(exit_cfg["Peer"]["PublicKey"], public(link["Interface"]["PrivateKey"]))
            self.assertEqual(link["Peer"]["Endpoint"], f"{site['exit']['ip']}:18004")
            self.assertEqual(exit_cfg["Peer"]["Endpoint"], f"{site['entry']['ip']}:18003")
            site["ports"]["primary"] += 1
            with self.assertRaises(ValueError):
                verify_bundle(site, folder)

    def test_interrupted_generation_can_restart(self):
        site = json.loads((ROOT / "config/site.example.json").read_text())
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with patch("tools.profiles.keypair", side_effect=OSError), self.assertRaises(OSError):
                generate(site, folder)
            self.assertEqual(list(folder.iterdir()), [])
            generate(site, folder)
            verify_bundle(site, folder)


if __name__ == "__main__":
    unittest.main()
