"""The network tools the AI can call, as the model sees them and as they run.

Read-only diagnostics: list_devices, show_routes, show_firewall, dns_lookup,
                       ping, traceroute, tcp_check
Changes (need human approval): apply_fix

Every tool returns JSON, so the model reads structured facts instead of
parsing CLI text.
"""
from __future__ import annotations

import ipaddress
import json
from typing import Any, Dict, List

from .network import DNS_SERVER, Network

_DEV = {"type": "string", "description": "Device name from list_devices, e.g. app-01"}
_TARGET = {"type": "string", "description": "Device name, DNS name (db.internal) or IP"}

TOOL_SPECS: Dict[str, Dict[str, Any]] = {
    "list_devices": {
        "description": "Inventory: every device with its role, DNS name and interface addresses.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "risky": False,
    },
    "show_routes": {
        "description": "Routing table of one device (connected subnets and static routes).",
        "input_schema": {"type": "object", "properties": {"device": _DEV},
                         "required": ["device"], "additionalProperties": False},
        "risky": False,
    },
    "show_firewall": {
        "description": "Inbound firewall rules of one device, in order. First match wins; anything unmatched is denied.",
        "input_schema": {"type": "object", "properties": {"device": _DEV},
                         "required": ["device"], "additionalProperties": False},
        "risky": False,
    },
    "dns_lookup": {
        "description": "Resolve a DNS name from a device, using the internal DNS server.",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}, "from_device": _DEV},
                         "required": ["name", "from_device"], "additionalProperties": False},
        "risky": False,
    },
    "ping": {
        "description": "ICMP echo from one device to a target.",
        "input_schema": {"type": "object", "properties": {"source": _DEV, "target": _TARGET},
                         "required": ["source", "target"], "additionalProperties": False},
        "risky": False,
    },
    "traceroute": {
        "description": "Show each hop from a device to a target, and where the path stops.",
        "input_schema": {"type": "object", "properties": {"source": _DEV, "target": _TARGET},
                         "required": ["source", "target"], "additionalProperties": False},
        "risky": False,
    },
    "tcp_check": {
        "description": "Try a TCP connection from a device to a target port (like `nc -z`).",
        "input_schema": {"type": "object",
                         "properties": {"source": _DEV, "target": _TARGET,
                                        "port": {"type": "integer", "minimum": 1, "maximum": 65535}},
                         "required": ["source", "target", "port"], "additionalProperties": False},
        "risky": False,
    },
    "apply_fix": {
        "description": ("Change the network configuration. A human must approve every change. "
                        "action=add_firewall_rule needs device, port, source (CIDR). "
                        "action=update_dns_record needs name, ip. "
                        "action=add_route needs device, destination (CIDR), next_hop (IP)."),
        "input_schema": {"type": "object",
                         "properties": {
                             "action": {"type": "string", "enum": ["add_firewall_rule", "update_dns_record", "add_route"]},
                             "device": {"type": "string"}, "port": {"type": "integer"},
                             "source": {"type": "string"}, "name": {"type": "string"}, "ip": {"type": "string"},
                             "destination": {"type": "string"}, "next_hop": {"type": "string"},
                             "reason": {"type": "string", "description": "One sentence: why this fixes the problem"}},
                         "required": ["action", "reason"], "additionalProperties": False},
        "risky": True,
    },
}


def tool_defs(names: List[str] = None) -> List[Dict[str, Any]]:
    names = names or list(TOOL_SPECS)
    return [{"name": n, "description": TOOL_SPECS[n]["description"],
             "input_schema": TOOL_SPECS[n]["input_schema"]} for n in names]


def is_risky(name: str) -> bool:
    return TOOL_SPECS[name]["risky"]


# ------------------------------------------------------------------ implementations

def _resolve_or_fail(net: Network, target: str) -> str:
    ip = net.resolve(target)
    if ip is None:
        raise ValueError(f"cannot resolve {target!r} (NXDOMAIN)")
    return ip


def list_devices(net: Network) -> Any:
    return [{"name": n, "role": d["role"], "dns_name": d["dns_name"], "interfaces": d["interfaces"]}
            for n, d in net.devices.items()]


def show_routes(net: Network, device: str) -> Any:
    d = net.device(device)
    connected = [{"destination": str(ipaddress.ip_interface(c).network), "next_hop": "connected", "interface": i}
                 for i, c in d["interfaces"].items()]
    return {"device": device, "routes": connected + d["routes"]}


def show_firewall(net: Network, device: str) -> Any:
    rules = [dict(rule, number=i) for i, rule in enumerate(net.device(device)["firewall"], 1)]
    return {"device": device, "rules": rules, "default": "deny"}


def dns_lookup(net: Network, name: str, from_device: str) -> Any:
    path = net.forward(from_device, DNS_SERVER)
    if not path["ok"] or not net.firewall_allows(path["device"], "udp", 53, net.primary_ip(from_device))["allowed"]:
        return {"name": name, "status": "TIMEOUT", "detail": f"DNS server {DNS_SERVER} not reachable from {from_device}"}
    ip = net.net["dns"].get(name)
    if ip is None:
        return {"name": name, "status": "NXDOMAIN"}
    return {"name": name, "status": "NOERROR", "answer": ip, "server": DNS_SERVER}


def ping(net: Network, source: str, target: str) -> Any:
    ip = _resolve_or_fail(net, target)
    path = net.forward(source, ip)
    if not path["ok"]:
        return {"target": ip, "result": "unreachable", "detail": path["reason"]}
    allowed = net.firewall_allows(path["device"], "icmp", None, net.primary_ip(source))
    if not allowed["allowed"] or not net.round_trip(source, path["device"], ip):
        return {"target": ip, "result": "timeout", "detail": "no echo reply"}
    return {"target": ip, "result": "reply", "hops": len(path["hops"]) - 1, "rtt_ms": round(0.4 * len(path["hops"]), 1)}


def traceroute(net: Network, source: str, target: str) -> Any:
    ip = _resolve_or_fail(net, target)
    path = net.forward(source, ip)
    hops = [{"hop": i, "ip": h["ip"], "device": h["device"]} for i, h in enumerate(path["hops"][1:], 1)]
    out = {"target": ip, "hops": hops, "reached": path["ok"]}
    if not path["ok"]:
        out["stopped_at"] = path["failed_at"]
        out["reason"] = path["reason"]
    return out


def tcp_check(net: Network, source: str, target: str, port: int) -> Any:
    ip = _resolve_or_fail(net, target)
    path = net.forward(source, ip)
    if not path["ok"]:
        return {"target": ip, "port": port, "result": "failed", "detail": path["reason"]}
    dst = path["device"]
    fw = net.firewall_allows(dst, "tcp", int(port), net.primary_ip(source))
    if not fw["allowed"]:
        return {"target": ip, "port": port, "result": "timeout",
                "detail": "no SYN-ACK: packets are being dropped (filtered)"}
    if not net.round_trip(source, dst, ip):
        return {"target": ip, "port": port, "result": "timeout", "detail": "no reply came back (return path broken)"}
    if int(port) not in net.device(dst)["listening"]:
        return {"target": ip, "port": port, "result": "refused", "detail": f"nothing listening on {dst}:{port}"}
    return {"target": ip, "port": port, "result": "open", "device": dst}


def apply_fix(net: Network, action: str, reason: str = "", **kw) -> Any:
    if action == "add_firewall_rule":
        ipaddress.ip_network(kw["source"])            # validates the CIDR
        rule = {"proto": "tcp", "port": int(kw["port"]), "source": kw["source"], "action": "allow"}
        net.device(kw["device"])["firewall"].insert(1, rule)   # after the ICMP rule, before the rest
        change = f"{kw['device']}: allow tcp/{kw['port']} from {kw['source']}"
    elif action == "update_dns_record":
        ipaddress.ip_address(kw["ip"])
        if kw["name"] not in net.net["dns"]:
            raise ValueError(f"no DNS record named {kw['name']!r}")
        old = net.net["dns"][kw["name"]]
        net.net["dns"][kw["name"]] = kw["ip"]
        change = f"DNS {kw['name']}: {old} -> {kw['ip']}"
    elif action == "add_route":
        ipaddress.ip_network(kw["destination"])
        ipaddress.ip_address(kw["next_hop"])
        net.device(kw["device"])["routes"].append({"destination": kw["destination"], "next_hop": kw["next_hop"]})
        change = f"{kw['device']}: route {kw['destination']} via {kw['next_hop']}"
    else:
        raise ValueError(f"unknown action {action!r}")
    net.changes.append(change)
    return {"applied": change}


IMPL = {"list_devices": list_devices, "show_routes": show_routes, "show_firewall": show_firewall,
        "dns_lookup": dns_lookup, "ping": ping, "traceroute": traceroute, "tcp_check": tcp_check,
        "apply_fix": apply_fix}


def run_tool(net: Network, name: str, args: Dict[str, Any]) -> str:
    """Run a tool and return JSON text. Raises ValueError/KeyError/TypeError on bad input."""
    if name not in IMPL:
        raise ValueError(f"unknown tool {name!r}")
    return json.dumps(IMPL[name](net, **args))
