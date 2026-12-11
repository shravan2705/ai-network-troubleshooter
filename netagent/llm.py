"""The agent's "brain": real Claude, or an offline stand-in.

Both have the same method:

    brain.respond(system, messages, tools) -> {"stop_reason": ..., "content": [blocks]}

* ClaudeBrain    calls the Claude API (needs credentials, costs a few cents per run).
* ScriptedBrain  offline, free, deterministic. It follows the same troubleshooting
  method a network engineer would (check the symptom -> DNS -> path -> firewall),
  and it decides every step from the real tool results. It is NOT told the answer.
"""
from __future__ import annotations

import ipaddress
import itertools
import json
import re
from typing import Any, Dict, List, Optional

MODEL = "claude-opus-5-5"


class ClaudeBrain:
    label = "Claude"

    def __init__(self, model: str = MODEL, client=None):
        import anthropic  # only needed in live mode
        # Reads ANTHROPIC_API_KEY or an `ant auth login` profile.
        self.client = client or anthropic.Anthropic()
        self.model = model

    def respond(self, system: str, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=messages,
            tools=tools,
            thinking={"type": "adaptive"},
            # If a safety classifier declines, the API retries on a fallback model in the same call.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            return {"stop_reason": "refusal", "content": [{"type": "text", "text": "[the model declined this request]"}]}
        # Send every block back unchanged next turn (thinking blocks included).
        return {"stop_reason": resp.stop_reason,
                "content": [b.model_dump(by_alias=True, exclude_none=True) for b in resp.content]}


TICKET = re.compile(r"([\w-]+) cannot connect to ([\w.\-]+) on port (\d+)")


class ScriptedBrain:
    label = "Agent (offline)"

    def __init__(self):
        self._ids = itertools.count(1)

    def _call(self, _tool: str, **args) -> Dict[str, Any]:
        return {"type": "tool_use", "id": f"toolu_offline_{next(self._ids):02d}", "name": _tool, "input": args}

    @staticmethod
    def _say(text: str, *calls) -> Dict[str, Any]:
        return {"stop_reason": "tool_use" if calls else "end_turn",
                "content": [{"type": "text", "text": text}, *calls]}

    @staticmethod
    def _history(messages) -> List[Dict[str, Any]]:
        calls, results = [], {}
        for m in messages:
            if not isinstance(m["content"], list):
                continue
            for b in m["content"]:
                if b.get("type") == "tool_use":
                    calls.append(b)
                elif b.get("type") == "tool_result":
                    results[b["tool_use_id"]] = b
        out = []
        for c in calls:
            r = results.get(c["id"], {})
            try:
                data = json.loads(r.get("content", "null"))
            except (TypeError, ValueError):
                data = r.get("content")
            out.append({"name": c["name"], "input": c["input"], "result": data, "error": r.get("is_error", False)})
        return out

    @staticmethod
    def _last(hist, name, **match) -> Optional[Dict[str, Any]]:
        for h in reversed(hist):
            if h["name"] == name and all(h["input"].get(k) == v for k, v in match.items()):
                return h
        return None

    # ------------------------------------------------------------------ playbook
    def respond(self, system, messages, tools):
        m = TICKET.search(messages[0]["content"])
        if not m:
            return self._say("Please describe the problem as: <device> cannot connect to <target> on port <port>.")
        src, target, port = m.group(1), m.group(2), int(m.group(3))
        hist = self._history(messages)
        inv_h, tcp_first = self._last(hist, "list_devices"), self._last(hist, "tcp_check")

        # 1. Reproduce the symptom and get the inventory (two tools at once).
        if not inv_h or not tcp_first:
            return self._say(f"First I'll reproduce the problem from {src} and pull the device inventory.",
                             self._call("list_devices"), self._call("tcp_check", source=src, target=target, port=port))
        inventory = inv_h["result"]
        fix = self._last(hist, "apply_fix")

        # 6. After a fix: verify it, then report.
        if fix and not fix["error"]:
            after = hist.index(fix)
            verify = next((h for h in hist[after + 1:] if h["name"] == "tcp_check"), None)
            if not verify:
                return self._say("Change applied. Re-testing the connection.",
                                 self._call("tcp_check", source=src, target=target, port=port))
            return self._say(self._report(src, target, port, hist, verify))
        if fix and fix["error"]:
            return self._say(self._report(src, target, port, hist, None))

        if tcp_first["result"].get("result") == "open":
            return self._say(f"No network fault: {src} connects to {target}:{port} fine "
                             f"({tcp_first['result']['target']}). The problem is likely in the application, "
                             "for example credentials or connection limits.")

        owner = next((d for d in inventory if d["dns_name"] == target), None)
        expected_ip = next(iter(owner["interfaces"].values())).split("/")[0] if owner else None

        # 2. DNS: does the name point at the right machine?
        dns = self._last(hist, "dns_lookup")
        if not dns:
            return self._say(f"The connection fails ({tcp_first['result'].get('detail')}). "
                             f"Checking DNS for {target} first.",
                             self._call("dns_lookup", name=target, from_device=src))
        answer = dns["result"].get("answer")
        if owner and answer and answer != expected_ip:
            return self._fix(f"DNS says {target} is {answer}, but the inventory shows {owner['name']} at {expected_ip}. "
                             "The record is stale.", tools,
                             action="update_dns_record", name=target, ip=expected_ip,
                             reason=f"{target} must point at {owner['name']} ({expected_ip})")

        # 3. Path: can packets get there?
        trace = self._last(hist, "traceroute")
        if not trace:
            return self._say(f"DNS is correct ({target} = {answer}). Tracing the path.",
                             self._call("traceroute", source=src, target=target))
        t = trace["result"]
        if not t["reached"]:
            routes = self._last(hist, "show_routes", device=t["stopped_at"])
            if not routes:
                return self._say(f"The path stops at {t['stopped_at']}: {t['reason']}. Reading its routing table.",
                                 self._call("show_routes", device=t["stopped_at"]))
            dst_net = next(str(ipaddress.ip_interface(c).network) for c in owner["interfaces"].values())
            statics = [r for r in routes["result"]["routes"] if r["next_hop"] != "connected"]
            gateway = statics[0]["next_hop"] if statics else None
            return self._fix(f"{t['stopped_at']} has no route to {dst_net} and no default route. "
                             f"Its other routes use gateway {gateway}.", tools,
                             action="add_route", device=t["stopped_at"], destination=dst_net, next_hop=gateway,
                             reason=f"send traffic for {dst_net} through the core router like the other subnets")

        # 4. Firewall: the path works, so is the port allowed?
        dst = t["hops"][-1]["device"]
        fw = self._last(hist, "show_firewall", device=dst)
        if not fw:
            return self._say(f"The path to {dst} works, so packets are dropped on arrival. Reading {dst}'s firewall.",
                             self._call("show_firewall", device=dst))
        src_cidr = next(iter(next(d for d in inventory if d["name"] == src)["interfaces"].values()))
        src_net = str(ipaddress.ip_interface(src_cidr).network)
        src_ip = src_cidr.split("/")[0]
        port_rules = [r for r in fw["result"]["rules"] if r["proto"] == "tcp" and r.get("port") == port]
        if not any(ipaddress.ip_address(src_ip) in ipaddress.ip_network(r["source"]) for r in port_rules):
            seen = ", ".join(f"rule {r['number']} allows {r['source']}" for r in port_rules) or "no rule for this port"
            return self._fix(f"{dst} allows tcp/{port} only from other sources ({seen}); {src} is {src_ip} "
                             "and falls through to the default deny.", tools,
                             action="add_firewall_rule", device=dst, port=port, source=src_net,
                             reason=f"allow the app subnet {src_net} to reach {dst} on {port}")
        return self._say(f"The firewall allows {src}, the path works and DNS is right, but the check failed: "
                         f"{tcp_first['result'].get('detail')}. This needs a human to look at {dst}.")

    def _fix(self, finding: str, tools, **change):
        if "apply_fix" not in {t["name"] for t in tools}:
            return self._say(f"{finding}\nRecommended change (not applied, read-only mode): {json.dumps(change)}")
        return self._say(f"{finding} Proposing a fix.", self._call("apply_fix", **change))

    @staticmethod
    def _report(src, target, port, hist, verify):
        fix = [h for h in hist if h["name"] == "apply_fix"][-1]
        first = next(h for h in hist if h["name"] == "tcp_check")
        lines = [f"Problem: {src} -> {target}:{port} failed: {first['result'].get('detail')}"]
        lines.append(f"Cause and fix: {fix['input']['reason']} ({fix['input']['action']}).")
        if verify is None:
            lines.append("Change NOT applied: the operator declined. Apply it in a change window: "
                         + json.dumps({k: v for k, v in fix["input"].items() if k != "reason"}))
        else:
            lines.append(f"Applied: {fix['result']['applied']}.")
            ok = verify["result"].get("result") == "open"
            lines.append(f"Verified: tcp_check is now {verify['result'].get('result')}" + (" ✔" if ok else " ✘"))
        return "\n".join(lines)


def get_brain(live: bool):
    return ClaudeBrain() if live else ScriptedBrain()
