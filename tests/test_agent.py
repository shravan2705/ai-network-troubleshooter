import json
import unittest

from netagent.llm import ClaudeBrain, ScriptedBrain
from netagent.loop import run_agent
from netsim.network import SCENARIOS, Network
from netsim.tools import run_tool, tool_defs


def run(scenario, **kw):
    net = Network(scenario)
    result = run_agent(SCENARIOS[scenario]["ticket"], ScriptedBrain(), net, verbose=False, **kw)
    return net, result


def connects(net):
    return json.loads(run_tool(net, "tcp_check", {"source": "app-01", "target": "db.internal", "port": 5432}))["result"] == "open"


class AgentTest(unittest.TestCase):
    def test_fixes_each_broken_scenario_with_one_change(self):
        expected = {"firewall": "db-01: allow tcp/5432 from 10.0.2.0/24",
                    "dns": "DNS db.internal: 10.0.3.31 -> 10.0.3.30",
                    "route": "app-01: route 10.0.3.0/24 via 10.0.2.1"}
        for scenario, change in expected.items():
            with self.subTest(scenario=scenario):
                net, r = run(scenario, approve=lambda c: True)
                self.assertEqual(r["changes"], [change])
                self.assertTrue(connects(net))
                self.assertIn("Verified: tcp_check is now open", r["answer"])

    def test_healthy_network_gets_no_change(self):
        net, r = run("healthy", approve=lambda c: True)
        self.assertEqual(r["changes"], [])
        self.assertIn("No network fault", r["answer"])

    def test_declined_change_is_not_applied(self):
        net, r = run("dns", approve=lambda c: False)
        self.assertEqual(r["changes"], [])
        self.assertFalse(connects(net))
        self.assertIn("NOT applied", r["answer"])

    def test_no_approver_means_no_change(self):
        net, r = run("firewall")
        self.assertEqual(r["changes"], [])

    def test_read_only_never_offers_apply_fix(self):
        seen = []

        class Spy(ScriptedBrain):
            def respond(self, system, messages, tools):
                seen.append({t["name"] for t in tools})
                return super().respond(system, messages, tools)

        net = Network("route")
        r = run_agent(SCENARIOS["route"]["ticket"], Spy(), net, read_only=True, verbose=False)
        self.assertTrue(all("apply_fix" not in s for s in seen))
        self.assertIn("Recommended change", r["answer"])
        self.assertEqual(net.changes, [])

    def test_parallel_first_step(self):
        _, r = run("firewall", approve=lambda c: True)
        first_results = r["messages"][2]["content"]
        self.assertEqual(len(first_results), 2)  # list_devices + tcp_check in one user message


class LiveRequestShapeTest(unittest.TestCase):
    def test_request_and_round_trip(self):
        try:
            import anthropic
        except ImportError:
            self.skipTest("anthropic not installed")
        try:
            import httpx2 as httpx     # anthropic 1.0 and later
        except ImportError:
            import httpx               # anthropic 0.x, the last to support Python 3.9
        sent = []

        def handler(req):
            sent.append((json.loads(req.content), req.headers.get("anthropic-beta", "")))
            return httpx.Response(200, json={
                "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                "stop_reason": "tool_use", "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
                "content": [{"type": "thinking", "thinking": "", "signature": "sig"},
                            {"type": "tool_use", "id": "toolu_1", "name": "list_devices", "input": {}}]})

        client = anthropic.Anthropic(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        reply = ClaudeBrain(client=client).respond("sys", [{"role": "user", "content": "x"}], tool_defs())
        body, beta = sent[0]
        self.assertEqual(body["model"], "claude-opus-5-5")
        self.assertEqual(body["thinking"], {"type": "adaptive"})
        self.assertEqual(body["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", beta)
        self.assertEqual(len(body["tools"]), 8)
        self.assertEqual([b["type"] for b in reply["content"]], ["thinking", "tool_use"])


if __name__ == "__main__":
    unittest.main()
