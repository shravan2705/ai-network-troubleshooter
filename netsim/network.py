"""A small simulated company network.

Everything here is made up and runs in memory: no command touches your real
network, and no data comes from the machine you run it on. Addresses are
private 10.0.0.0/8 ranges.

                    ┌──────────────── core-router ────────────────┐
                    │ ge3 10.0.0.1   ge0 10.0.1.1   ge1 10.0.2.1   ge2 10.0.3.1
                    │                                              │
   10.0.0.0/24 (infra)   10.0.1.0/24 (web)   10.0.2.0/24 (app)   10.0.3.0/24 (data)
      dns-01 .2             web-01 .10          app-01 .20          db-01 .30

The simulator does real lookups: longest-prefix-match routing, first-match
firewall rules with default deny, DNS from a zone file, and listening ports.
"""
from __future__ import annotations

import copy
import ipaddress
from typing import Any, Dict, List, Optional

DNS_SERVER = "10.0.0.2"
ICMP_FROM_PRIVATE = {"proto": "icmp", "source": "10.0.0.0/8", "action": "allow"}

BASE: Dict[str, Any] = {
    "devices": {
        "core-router": {
            "role": "router", "dns_name": None,
            "interfaces": {"ge3": "10.0.0.1/24", "ge0": "10.0.1.1/24", "ge1": "10.0.2.1/24", "ge2": "10.0.3.1/24"},
            "routes": [], "listening": [], "firewall": [ICMP_FROM_PRIVATE],
        },
        "dns-01": {
            "role": "dns server", "dns_name": "dns.internal",
            "interfaces": {"eth0": "10.0.0.2/24"},
            "routes": [{"destination": "0.0.0.0/0", "next_hop": "10.0.0.1"}],
            "listening": [53],
            "firewall": [ICMP_FROM_PRIVATE, {"proto": "udp", "port": 53, "source": "10.0.0.0/8", "action": "allow"}],
        },
        "web-01": {
            "role": "web server", "dns_name": "web.internal",
            "interfaces": {"eth0": "10.0.1.10/24"},
            "routes": [{"destination": "0.0.0.0/0", "next_hop": "10.0.1.1"}],
            "listening": [443],
            "firewall": [ICMP_FROM_PRIVATE, {"proto": "tcp", "port": 443, "source": "0.0.0.0/0", "action": "allow"}],
        },
        "app-01": {
            "role": "application server", "dns_name": "app.internal",
            "interfaces": {"eth0": "10.0.2.20/24"},
            "routes": [{"destination": "0.0.0.0/0", "next_hop": "10.0.2.1"}],
            "listening": [8080],
            "firewall": [ICMP_FROM_PRIVATE, {"proto": "tcp", "port": 8080, "source": "10.0.1.0/24", "action": "allow"}],
        },
        "db-01": {
            "role": "postgres database", "dns_name": "db.internal",
            "interfaces": {"eth0": "10.0.3.30/24"},
            "routes": [{"destination": "0.0.0.0/0", "next_hop": "10.0.3.1"}],
            "listening": [5432],
            "firewall": [ICMP_FROM_PRIVATE,
                         {"proto": "tcp", "port": 5432, "source": "10.0.2.0/24", "action": "allow"},
                         {"proto": "tcp", "port": 22, "source": "10.0.9.0/24", "action": "allow"}],
        },
    },
    "dns": {"dns.internal": "10.0.0.2", "web.internal": "10.0.1.10",
            "app.internal": "10.0.2.20", "db.internal": "10.0.3.30"},
}


def _break_firewall(net):   # a change ticket typed the web subnet instead of the app subnet
    net["devices"]["db-01"]["firewall"][1]["source"] = "10.0.1.0/24"


def _break_dns(net):        # the database moved to .31 and back; the DNS record still says .31
    net["dns"]["db.internal"] = "10.0.3.31"


def _break_route(net):      # someone replaced app-01's default route with narrow ones
    net["devices"]["app-01"]["routes"] = [
        {"destination": "10.0.0.0/24", "next_hop": "10.0.2.1"},
        {"destination": "10.0.1.0/24", "next_hop": "10.0.2.1"},
    ]


SCENARIOS = {
    "firewall": {"break": _break_firewall,
                 "ticket": "app-01 cannot connect to db.internal on port 5432. It worked before last night's firewall change."},
    "dns": {"break": _break_dns,
            "ticket": "app-01 cannot connect to db.internal on port 5432 since the database maintenance this morning."},
    "route": {"break": _break_route,
              "ticket": "app-01 cannot connect to db.internal on port 5432 after a routing cleanup on the app servers."},
    "healthy": {"break": lambda net: None,
                "ticket": "app-01 cannot connect to db.internal on port 5432, says a user. Please check."},
}


class Network:
    def __init__(self, scenario: str = "healthy"):
        if scenario not in SCENARIOS:
            raise ValueError(f"unknown scenario {scenario!r}; choose from {', '.join(SCENARIOS)}")
        self.scenario = scenario
        self.net = copy.deepcopy(BASE)
        SCENARIOS[scenario]["break"](self.net)
        self.changes: List[str] = []

    # ------------------------------------------------------------- lookups
    @property
    def devices(self) -> Dict[str, Any]:
        return self.net["devices"]

    def device(self, name: str) -> Dict[str, Any]:
        if name not in self.devices:
            raise ValueError(f"no device named {name!r}")
        return self.devices[name]

    def owner(self, ip: str) -> Optional[str]:
        for name, d in self.devices.items():
            if any(cidr.split("/")[0] == ip for cidr in d["interfaces"].values()):
                return name
        return None

    def primary_ip(self, name: str) -> str:
        return next(iter(self.device(name)["interfaces"].values())).split("/")[0]

    def resolve(self, name_or_ip: str) -> Optional[str]:
        try:
            ipaddress.ip_address(name_or_ip)
            return name_or_ip
        except ValueError:
            return self.net["dns"].get(name_or_ip)

    def _next_hop(self, dev_name: str, dst: str):
        """Longest-prefix match over connected subnets and static routes."""
        d = self.device(dev_name)
        ip = ipaddress.ip_address(dst)
        best = None
        for cidr in d["interfaces"].values():
            net = ipaddress.ip_interface(cidr).network
            if ip in net and (best is None or net.prefixlen > best[0].prefixlen):
                best = (net, "connected")
        for r in d["routes"]:
            net = ipaddress.ip_network(r["destination"])
            if ip in net and (best is None or net.prefixlen > best[0].prefixlen):
                best = (net, r["next_hop"])
        return best

    def forward(self, src: str, dst: str) -> Dict[str, Any]:
        """Walk the path hop by hop. Returns hops and, on failure, where and why."""
        hops = [{"device": src, "ip": self.primary_ip(src)}]
        current = src
        for _ in range(8):
            match = self._next_hop(current, dst)
            if match is None:
                return {"ok": False, "hops": hops, "failed_at": current,
                        "reason": f"no route to {dst} in {current}'s routing table"}
            net, nh = match
            if nh == "connected":
                target = self.owner(dst)
                if target is None:
                    return {"ok": False, "hops": hops, "failed_at": current,
                            "reason": f"no host answers at {dst} on {net} (ARP failed)"}
                hops.append({"device": target, "ip": dst})
                return {"ok": True, "hops": hops, "device": target}
            nxt = self.owner(nh)
            if nxt is None:
                return {"ok": False, "hops": hops, "failed_at": current, "reason": f"next hop {nh} is unreachable"}
            hops.append({"device": nxt, "ip": nh})
            current = nxt
        return {"ok": False, "hops": hops, "failed_at": current, "reason": "TTL exceeded (routing loop)"}

    def firewall_allows(self, dev_name: str, proto: str, port: Optional[int], src_ip: str) -> Dict[str, Any]:
        for i, rule in enumerate(self.device(dev_name)["firewall"], 1):
            if rule["proto"] != proto:
                continue
            if proto != "icmp" and rule.get("port") != port:
                continue
            if ipaddress.ip_address(src_ip) in ipaddress.ip_network(rule["source"]):
                return {"allowed": rule["action"] == "allow", "rule": i}
        return {"allowed": False, "rule": "default deny"}

    def round_trip(self, src: str, dst_dev: str, dst_ip: str) -> bool:
        """Replies need a route back too."""
        return self.forward(dst_dev, self.primary_ip(src))["ok"]
