# ai-network-troubleshooter — an AI agent that diagnoses and fixes network problems

[![ci](https://github.com/shravan2705/ai-network-troubleshooter/actions/workflows/ci.yml/badge.svg)](https://github.com/shravan2705/ai-network-troubleshooter/actions/workflows/ci.yml)

Give the agent a ticket like *"app-01 cannot connect to db.internal on port 5432"*. It
troubleshoots the way a network engineer does: reproduce the problem, check DNS, trace the
path, read the firewall. Then it finds the root cause, **asks a human before changing
anything**, applies the smallest fix, and re-tests to prove it worked.

It runs against a **simulated network**, so it's safe to try anywhere:

- No command touches your real network.
- No data is read from the machine you run it on: no hostnames, IPs, interfaces or config.
- It runs **offline and free** by default. Add `--live` to have Claude drive the investigation.

**Try it now** (Python 3.9+, nothing to install):

```bash
git clone https://github.com/shravan2705/ai-network-troubleshooter && cd ai-network-troubleshooter
python3 troubleshoot.py --scenario firewall
```

It finds a blocked port and asks you before it changes the firewall. More options are in the [quick start](#quick-start).

<picture>
  <source media="(prefers-color-scheme: dark) and (max-width: 600px)" srcset="docs/flow-dark-narrow.svg">
  <source media="(max-width: 600px)" srcset="docs/flow-light-narrow.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/flow-dark.svg">
  <img src="docs/flow-light.svg" width="100%" alt="A ticket goes to the agent, which runs diagnostics: DNS lookup, traceroute, routes and firewall. A human approves the one proposed change. The agent applies it and re-tests. If declined, nothing changes.">
</picture>

---

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [The simulated network](#the-simulated-network)
- [The four scenarios](#the-four-scenarios)
- [A full run, step by step](#a-full-run-step-by-step)
- [Safety: approvals and read-only mode](#safety-approvals-and-read-only-mode)
- [Use real Claude (`--live`)](#use-real-claude---live)
- [Run the tools yourself](#run-the-tools-yourself)
- [How it works](#how-it-works)
- [Add your own scenario](#add-your-own-scenario)
- [Security view](#security-view)
- [Tests](#tests)
- [Taking this to a real network](#taking-this-to-a-real-network)
- [FAQ](#faq)

---

## What it does

| Step | What the agent does | Tool it uses |
|---|---|---|
| 1. Reproduce | Confirms the failure, and pulls the device inventory at the same time | `tcp_check`, `list_devices` |
| 2. DNS | Does the name point at the right machine? | `dns_lookup` |
| 3. Path | Can packets get there? Where do they stop? | `traceroute`, `show_routes` |
| 4. Firewall | The path works, so is the port allowed? | `show_firewall` |
| 5. Fix | Proposes the smallest change and waits for a human yes/no | `apply_fix` |
| 6. Verify | Re-runs the original test and reports problem, cause, fix and result | `tcp_check` |

## Quick start

You need Python 3.9 or newer. Nothing to install for the offline mode.

```bash
git clone https://github.com/shravan2705/ai-network-troubleshooter
cd ai-network-troubleshooter

python3 troubleshoot.py --list                          # see the scenarios
python3 troubleshoot.py --scenario firewall             # asks you before any change
python3 troubleshoot.py --scenario dns --approve yes    # auto-approve, good for demos
python3 troubleshoot.py --scenario route --read-only    # diagnose only, never change
python3 -m unittest discover -s tests -v                # 15 tests
```

| Option | What it does |
|---|---|
| `--scenario` | `firewall`, `dns`, `route` or `healthy` (default `firewall`) |
| `--approve` | `ask` (default: prompts you), `yes` or `no` when the agent wants to change something |
| `--read-only` | The agent never gets the `apply_fix` tool. It reports a recommended change instead |
| `--live` | Use Claude through the API instead of the offline agent |
| `--list` | Print the scenarios and their tickets |

## The simulated network

A small company network: four subnets joined by one core router. All addresses are private
(`10.0.0.0/8`) and made up.

```
                    ┌──────────────── core-router ────────────────┐
                    │ ge3 10.0.0.1   ge0 10.0.1.1   ge1 10.0.2.1   ge2 10.0.3.1
                    │                                              │
   10.0.0.0/24 (infra)   10.0.1.0/24 (web)   10.0.2.0/24 (app)   10.0.3.0/24 (data)
      dns-01 .2             web-01 .10          app-01 .20          db-01 .30
      udp/53                tcp/443             tcp/8080            tcp/5432 (postgres)
```

The simulator isn't a lookup table of answers. It actually computes each result:

- **Routing:** longest-prefix match over connected subnets and static routes, hop by hop, with loop protection.
- **Firewalls:** inbound rules on each device, checked in order. The first match wins, and anything unmatched is denied.
- **DNS:** a zone file on `dns-01`. Lookups only work if the DNS server is reachable.
- **Services:** each device lists the ports it listens on, so you get *open*, *refused* (nothing listening) or *timeout* (filtered), like a real `nc -z`.
- **Return path:** replies need a route back too.

## The four scenarios

Each scenario breaks one thing, the way real outages happen. The agent is given only the
ticket. It is **not** told what's broken.

| Scenario | Ticket the agent gets | What's actually wrong | Symptom the agent sees first |
|---|---|---|---|
| `firewall` | "…It worked before last night's firewall change." | db-01's rule allows the **web** subnet (10.0.1.0/24) instead of the **app** subnet | `timeout`: packets dropped (filtered) |
| `dns` | "…since the database maintenance this morning." | `db.internal` still points at the old IP 10.0.3.31 | `failed`: no host answers at 10.0.3.31 |
| `route` | "…after a routing cleanup on the app servers." | app-01's default route was replaced by narrow routes that skip 10.0.3.0/24 | `failed`: no route to 10.0.3.30 |
| `healthy` | "…says a user. Please check." | Nothing. Checks the agent doesn't invent a problem | `open` |

## A full run, step by step

Real output of `python3 troubleshoot.py --scenario firewall --approve yes` (long tool results
are cut at 120 characters on screen):

```text
Ticket: app-01 cannot connect to db.internal on port 5432. It worked before last night's firewall change.

[step 1]
  Agent (offline): First I'll reproduce the problem from app-01 and pull the device inventory.
  -> list_devices({})
  -> tcp_check({"source": "app-01", "target": "db.internal", "port": 5432})
  <- [{"name": "core-router", "role": "router", "dns_name": null, "interfaces": {"ge3": "10.0.0.1/24", "ge0": "10.0.1.1/24", ...
  <- {"target": "10.0.3.30", "port": 5432, "result": "timeout", "detail": "no SYN-ACK: packets are being dropped (filtered)"}

[step 2]
  Agent (offline): The connection fails (no SYN-ACK: packets are being dropped (filtered)). Checking DNS for db.internal first.
  -> dns_lookup({"name": "db.internal", "from_device": "app-01"})
  <- {"name": "db.internal", "status": "NOERROR", "answer": "10.0.3.30", "server": "10.0.0.2"}

[step 3]
  Agent (offline): DNS is correct (db.internal = 10.0.3.30). Tracing the path.
  -> traceroute({"source": "app-01", "target": "db.internal"})
  <- {"target": "10.0.3.30", "hops": [{"hop": 1, "ip": "10.0.2.1", "device": "core-router"}, {"hop": 2, "ip": "10.0.3.30", "d...

[step 4]
  Agent (offline): The path to db-01 works, so packets are dropped on arrival. Reading db-01's firewall.
  -> show_firewall({"device": "db-01"})
  <- {"device": "db-01", "rules": [{"proto": "icmp", "source": "10.0.0.0/8", "action": "allow", "number": 1}, {"proto": "tcp"...

[step 5]
  Agent (offline): db-01 allows tcp/5432 only from other sources (rule 2 allows 10.0.1.0/24); app-01 is 10.0.2.20 and falls through to the default deny. Proposing a fix.
  -> apply_fix({"action": "add_firewall_rule", "device": "db-01", "port": 5432, "source": "10.0.2.0/24", "reason": "allow the app subnet 10.0.2.0/24 to reach db-01 on 5432"})

  !! CHANGE REQUEST: {"action": "add_firewall_rule", "device": "db-01", "port": 5432, "source": "10.0.2.0/24", "reason": "allow the app subnet 10.0.2.0/24 to reach db-01 on 5432"}
  !! operator: yes
  <- {"applied": "db-01: allow tcp/5432 from 10.0.2.0/24"}

[step 6]
  Agent (offline): Change applied. Re-testing the connection.
  -> tcp_check({"source": "app-01", "target": "db.internal", "port": 5432})
  <- {"target": "10.0.3.30", "port": 5432, "result": "open", "device": "db-01"}

[step 7]
  Agent (offline): Problem: app-01 -> db.internal:5432 failed: no SYN-ACK: packets are being dropped (filtered)
      Cause and fix: allow the app subnet 10.0.2.0/24 to reach db-01 on 5432 (add_firewall_rule).
      Applied: db-01: allow tcp/5432 from 10.0.2.0/24.
      Verified: tcp_check is now open ✔

Done in 7 model calls. Changes made: ['db-01: allow tcp/5432 from 10.0.2.0/24']
```

The other scenarios take a different path through the same method:

```text
dns      ->  dns_lookup finds 10.0.3.31, inventory says db-01 is 10.0.3.30
             fix: DNS db.internal: 10.0.3.31 -> 10.0.3.30              (5 model calls, verified open)
route    ->  traceroute stops at app-01, show_routes has no route to 10.0.3.0/24
             fix: app-01: route 10.0.3.0/24 via 10.0.2.1               (7 model calls, verified open)
healthy  ->  "No network fault: app-01 connects to db.internal:5432 fine (10.0.3.30).
              The problem is likely in the application, for example credentials or connection limits."
             no change made                                             (2 model calls)
```

## Safety: approvals and read-only mode

An agent that can change a network needs guardrails. These are built into the loop, not left
to the model:

- **Every change needs a human.** `apply_fix` is marked risky. The loop stops and asks. With no approver, the answer is no.
- **Declined means declined.** The agent is told not to retry and to report the change as a recommendation:

  ```text
  $ python3 troubleshoot.py --scenario dns --approve no
  ...
    Agent (offline): Problem: app-01 -> db.internal:5432 failed: no host answers at 10.0.3.31 on 10.0.3.0/24 (ARP failed)
        Cause and fix: db.internal must point at db-01 (10.0.3.30) (update_dns_record).
        Change NOT applied: the operator declined. Apply it in a change window: {"action": "update_dns_record", "name": "db.internal", "ip": "10.0.3.30"}

  Done in 4 model calls. Changes made: none
  ```

- **Read-only mode removes the tool entirely.** With `--read-only` the model never sees `apply_fix`, so it can't even ask:

  ```text
  $ python3 troubleshoot.py --scenario route --read-only
  ...
    Agent (offline): app-01 has no route to 10.0.3.0/24 and no default route. Its other routes use gateway 10.0.2.1.
        Recommended change (not applied, read-only mode): {"action": "add_route", "device": "app-01", "destination": "10.0.3.0/24", "next_hop": "10.0.2.1", ...}
  ```

- **Changes are narrow and validated.** `apply_fix` supports only three actions (add a firewall rule, update a DNS record, add a route). It checks every IP and CIDR, and it records each change.
- **Every change needs a reason.** `apply_fix` requires a one-sentence `reason`, shown in the approval prompt.
- **Verify after changing.** The agent re-tests after every fix and reports whether it worked.
- **A step limit** (`max_steps=12`) stops a runaway loop.

## Use real Claude (`--live`)

The offline agent follows a fixed method. With `--live`, Claude plans the investigation
itself, using the same tools, the same approval gate and the same simulated network.

```bash
pip install -r requirements.txt
ant auth login                    # or: export ANTHROPIC_API_KEY=...  (ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)
python3 troubleshoot.py --scenario firewall --live
```

- Model: `claude-opus-5-5` with adaptive thinking.
- It opts into the API's server-side refusal fallback, and sends every response block back unchanged on the next turn.
- A run is a handful of API calls, usually a few cents.
- Only the system prompt, the ticket, the tool definitions and the simulated tool results are sent to the API.

The offline agent is labelled `Agent (offline)` in the output and Claude is labelled `Claude`,
so you always know which one produced an answer.

## Run the tools yourself

See exactly what the agent sees, without any AI:

```bash
python3 netcli.py --scenario route traceroute source=app-01 target=db.internal
python3 netcli.py --scenario firewall show_firewall device=db-01
python3 netcli.py --scenario dns dns_lookup name=db.internal from_device=app-01
python3 netcli.py list_devices
```

```text
$ python3 netcli.py --scenario route traceroute source=app-01 target=db.internal
{
  "target": "10.0.3.30",
  "hops": [],
  "reached": false,
  "stopped_at": "app-01",
  "reason": "no route to 10.0.3.30 in app-01's routing table"
}
```

| Tool | Read-only? | What it returns |
|---|---|---|
| `list_devices` | yes | Every device with role, DNS name and interface addresses |
| `show_routes` | yes | Connected subnets and static routes of one device |
| `show_firewall` | yes | Numbered inbound rules plus the default action |
| `dns_lookup` | yes | `NOERROR` + answer, `NXDOMAIN`, or `TIMEOUT` if DNS is unreachable |
| `ping` | yes | `reply` with hops and RTT, `timeout`, or `unreachable` |
| `traceroute` | yes | Each hop, whether it reached the target, and where and why it stopped |
| `tcp_check` | yes | `open`, `refused`, `timeout` (filtered), or `failed` (no path) |
| `apply_fix` | **no, needs approval** | The change that was applied |

Tools return **JSON, not CLI text**, so the model reads facts instead of parsing output.

## How it works

```
 ticket ──► agent loop (netagent/loop.py) ──► brain.respond(...)  ── Claude or offline agent
                 ▲                                │ tool calls
                 │ tool results (JSON)            ▼
                 └──────── netsim/tools.py ──► netsim/network.py (simulated network)
                               ▲
                     risky tool? ──► human approval (troubleshoot.py)
```

The loop is the same pattern as any tool-using agent:

1. Send the ticket, the system prompt and the tool definitions to the brain.
2. If it asks for tools, run them. Risky ones go through the approval gate first. Send **all** results back in **one** message.
3. Repeat until the brain stops asking for tools, then print its final answer.

```
netsim/network.py    the simulated network: topology, routing, firewalls, DNS, scenarios
netsim/tools.py      tool schemas the model sees + their implementations
netagent/llm.py      ClaudeBrain (API) and ScriptedBrain (offline troubleshooting method)
netagent/loop.py     the agent loop: approvals, read-only mode, step limit
troubleshoot.py      main command
netcli.py            run one tool by hand
tests/               15 tests (simulator, agent, live request shape without network)
```

## Add your own scenario

Add a function that breaks something, and a ticket, in `netsim/network.py`:

```python
def _break_return_path(net):   # db-01 lost its default route: requests arrive, replies can't leave
    net["devices"]["db-01"]["routes"] = []

SCENARIOS["return-path"] = {
    "break": _break_return_path,
    "ticket": "app-01 cannot connect to db.internal on port 5432 after a change on the database host.",
}
```

Then run `python3 troubleshoot.py --scenario return-path --live` and see whether Claude finds it.
The offline agent only knows the DNS / route / firewall method, so new kinds of faults are a
good way to see the difference between a fixed method and a model that reasons.

## Security view

How this project maps to the [OWASP Top 10 for Agentic Applications](https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/), including what it does **not** cover.

| Risk | Control in this repo | Proof | Not covered |
|---|---|---|---|
| **ASI02 Tool Misuse** | Only three narrow change types, each validated and approved by a person; read-only mode removes the tool | `test_declined_change_is_not_applied`, `test_read_only_never_offers_apply_fix` | Automatic rollback of an approved change that turns out wrong |
| **ASI09 Human-Agent Trust Exploitation** | Every proposed change must state its reason, and no approver means no change | `test_no_approver_means_no_change` | An approver who clicks yes without reading |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

15 tests. They cover longest-prefix routing, first-match firewalls, DNS failures and
open/refused/filtered results. They also check that the agent fixes every broken scenario
with exactly one change and leaves the healthy network alone. Declined and read-only runs must
change nothing, the first step must send two tool calls at once, and the live request must have
the right model, thinking, fallback and tools (checked against a fake HTTP server, so no API
call is made). CI runs them on every push and pull request.

## Taking this to a real network

The agent and the safety gate stay the same. Only `netsim/tools.py` changes: each tool calls
a real, **read-only** source instead of the simulator.

| Tool | Real-world source |
|---|---|
| `list_devices` | NetBox, or your cloud inventory (AWS `describe-instances`, Azure Resource Graph) |
| `show_routes` | Cloud route tables, or `show ip route` over SSH with a read-only account |
| `show_firewall` | Security groups / NSGs / firewall policies through the cloud API |
| `traceroute`, `tcp_check` | A small probe agent in each subnet, or AWS VPC Reachability Analyzer |
| `dns_lookup` | Your resolver, or Route 53 / Cloud DNS APIs |
| `apply_fix` | A pull request to your Terraform repo instead of a live change, reviewed like any other |

Rules worth keeping when you do:

- Give the agent **read-only credentials**. Make changes go through a pull request or a change ticket, never directly.
- Treat device output as **data, not instructions**. A hostname or description field can contain text meant to trick a model.
- Log every tool call and every approval, so you can audit what the agent did.
- Don't send secrets, customer data or full configs to the model when a summary will do.

## FAQ

**Is the offline agent "AI"?** No. It follows a fixed troubleshooting method, but it makes every
decision from the real tool results and isn't told the answer. It exists so the demo runs free,
offline and the same every time, in tests and in CI. Use `--live` to see Claude do the reasoning.

**Does it read anything from my computer or network?** No. Every device, address, route and rule
lives in `netsim/network.py`. The only network traffic is the API call in `--live` mode.

**Why simulate instead of using containers?** It starts instantly, needs no Docker or root, and
breaks things the same way every time. That makes it good for learning and for tests.

**Can it handle more than one fault at a time?** The offline agent fixes one cause per run. Run it
again after a fix and it continues. With `--live`, Claude decides for itself whether to keep
investigating after the first fix.

## Related

- [build-ai-agents](https://github.com/shravan2705/build-ai-agents): the agent loop explained in 4 lessons
- [mcp-server-starter](https://github.com/shravan2705/mcp-server-starter): expose tools like these over MCP
- [rag-from-scratch](https://github.com/shravan2705/rag-from-scratch): answer questions from runbooks
- [memory-agent](https://github.com/shravan2705/memory-agent): long-term memory for agents

MIT licensed.
