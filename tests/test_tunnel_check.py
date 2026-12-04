import unittest
from unittest.mock import patch

from tools.deployment import check


class TunnelCheck(unittest.TestCase):
    site = {"exit": {"ip": "198.51.100.20"}, "ports": {"primary": 40125, "reserve": 40126}}

    @patch("tools.deployment.remote")
    def test_translated_source_port_still_checks_traffic(self, remote):
        remote.side_effect = ["40126 40126", "198.51.100.20:52001", None]
        check(self.site)
        probe = remote.call_args.args[2]
        self.assertIn("ping -c 3", probe)
        self.assertIn("ip=198.51.100.20", probe)
        self.assertIn("systemctl is-active vpn-port-failover.timer", probe)

    @patch("tools.deployment.remote")
    def test_wrong_exit_address_fails(self, remote):
        remote.side_effect = ["40125 40125", "192.0.2.10:40125"]
        with self.assertRaises(ValueError):
            check(self.site)
