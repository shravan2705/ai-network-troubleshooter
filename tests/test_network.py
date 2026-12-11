import json
import unittest

from netsim.network import Network
from netsim.tools import run_tool


def call(net, tool, **args):
    return json.loads(run_tool(net, tool, args))


class SimulatorTest(unittest.TestCase):
    def test_healthy_network_connects(self):
        net = Network("healthy")
        self.assertEqual(call(net, "tcp_check", source="app-01", target="db.internal", port=5432)["result"], "open")
        self.assertEqual(call(net, "ping", source="web-01", target="10.0.3.30")["result"], "reply")

    def test_traceroute_goes_through_router(self):
        t = call(Network("healthy"), "traceroute", source="app-01", target="db.internal")
        self.assertTrue(t["reached"])
        self.assertEqual([h["device"] for h in t["hops"]], ["core-router", "db-01"])

    def test_longest_prefix_match_wins(self):
        net = Network("healthy")
        net.devices["app-01"]["routes"].append({"destination": "10.0.3.0/24", "next_hop": "10.0.2.99"})
        self.assertIn("next hop 10.0.2.99 is unreachable", call(net, "traceroute", source="app-01", target="10.0.3.30")["reason"])

    def test_firewall_first_match_and_default_deny(self):
        net = Network("firewall")
        self.assertEqual(net.firewall_allows("db-01", "tcp", 5432, "10.0.2.20"), {"allowed": False, "rule": "default deny"})
        self.assertEqual(net.firewall_allows("db-01", "tcp", 5432, "10.0.1.10")["rule"], 2)

    def test_refused_when_nothing_listens(self):
        r = call(Network("healthy"), "tcp_check", source="app-01", target="db.internal", port=6379)
        self.assertEqual(r["result"], "timeout")  # filtered first: firewall has no rule for 6379
        net = Network("healthy")
        net.devices["db-01"]["firewall"].append({"proto": "tcp", "port": 6379, "source": "10.0.0.0/8", "action": "allow"})
        self.assertEqual(call(net, "tcp_check", source="app-01", target="db.internal", port=6379)["result"], "refused")

    def test_each_scenario_has_its_own_symptom(self):
        details = {s: call(Network(s), "tcp_check", source="app-01", target="db.internal", port=5432)["detail"]
                   for s in ("firewall", "dns", "route")}
        self.assertIn("filtered", details["firewall"])
        self.assertIn("ARP failed", details["dns"])
        self.assertIn("no route", details["route"])

    def test_dns_nxdomain_and_unknown_device(self):
        net = Network("healthy")
        self.assertEqual(call(net, "dns_lookup", name="nope.internal", from_device="app-01")["status"], "NXDOMAIN")
        with self.assertRaises(ValueError):
            run_tool(net, "show_routes", {"device": "laptop-99"})

    def test_apply_fix_validates_input(self):
        net = Network("firewall")
        with self.assertRaises(ValueError):
            run_tool(net, "apply_fix", {"action": "add_firewall_rule", "device": "db-01", "port": 5432,
                                        "source": "not-a-cidr", "reason": "x"})
        with self.assertRaises(ValueError):
            run_tool(net, "apply_fix", {"action": "update_dns_record", "name": "new.internal", "ip": "10.0.3.30", "reason": "x"})
        self.assertEqual(net.changes, [])


if __name__ == "__main__":
    unittest.main()
