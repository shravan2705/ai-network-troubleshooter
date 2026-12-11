"""Run the network tools yourself, without any AI, to see what the agent sees.

    python netcli.py --scenario firewall tcp_check source=app-01 target=db.internal port=5432
    python netcli.py --scenario route traceroute source=app-01 target=db.internal
    python netcli.py list_devices
"""
import argparse
import json

from netsim.network import SCENARIOS, Network
from netsim.tools import TOOL_SPECS, run_tool

p = argparse.ArgumentParser(description="Call one simulated network tool.")
p.add_argument("--scenario", default="healthy", choices=list(SCENARIOS))
p.add_argument("tool", choices=[t for t in TOOL_SPECS if t != "apply_fix"])
p.add_argument("args", nargs="*", help="key=value pairs, e.g. source=app-01 port=5432")
a = p.parse_args()

kwargs = {}
for pair in a.args:
    k, _, v = pair.partition("=")
    kwargs[k] = int(v) if v.isdigit() else v
print(json.dumps(json.loads(run_tool(Network(a.scenario), a.tool, kwargs)), indent=2))
