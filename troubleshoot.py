"""Let an AI agent troubleshoot a broken (simulated) network.

    python troubleshoot.py --scenario firewall               # asks you before any change
    python troubleshoot.py --scenario dns --approve yes      # auto-approve (demos)
    python troubleshoot.py --scenario route --read-only      # diagnose only, never change
    python troubleshoot.py --scenario firewall --live        # real Claude instead of the offline agent
    python troubleshoot.py --list
"""
import argparse
import json

from netagent.llm import get_brain
from netagent.loop import run_agent
from netsim.network import SCENARIOS, Network

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("--scenario", default="firewall", choices=list(SCENARIOS))
p.add_argument("--approve", choices=["ask", "yes", "no"], default="ask",
               help="what to answer when the agent wants to change the network")
p.add_argument("--read-only", action="store_true", help="diagnose only; apply_fix is not offered")
p.add_argument("--live", action="store_true", help="use Claude via the API")
p.add_argument("--list", action="store_true", help="list scenarios and exit")
a = p.parse_args()

if a.list:
    for name, s in SCENARIOS.items():
        print(f"{name:<10} {s['ticket']}")
    raise SystemExit


def approve(change):
    print(f"\n  !! CHANGE REQUEST: {json.dumps(change)}")
    if a.approve != "ask":
        print(f"  !! operator: {a.approve}")
        return a.approve == "yes"
    return input("  !! approve this change? [y/N] ").strip().lower() == "y"


net = Network(a.scenario)
result = run_agent(SCENARIOS[a.scenario]["ticket"], get_brain(a.live), net, read_only=a.read_only, approve=approve)
print(f"\nDone in {result['steps']} model calls. Changes made: {result['changes'] or 'none'}")
