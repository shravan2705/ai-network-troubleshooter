"""The agent loop: ask the model, run the tools it asks for, repeat until it stops."""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from netsim.network import Network
from netsim.tools import is_risky, run_tool, tool_defs

SYSTEM = (
    "You are a senior network engineer troubleshooting a ticket on an internal network. "
    "Work like this: reproduce the symptom, then check DNS, then the path, then firewalls. "
    "Base every claim on tool output. Make the smallest change that fixes the cause, only "
    "through apply_fix, and re-test after any change. Finish with: problem, cause, fix, verification."
)


def _show(block: Dict[str, Any], label: str) -> None:
    if block["type"] == "text" and block["text"].strip():
        print(f"  {label}: " + block["text"].replace("\n", "\n      "))
    elif block["type"] == "tool_use":
        print(f"  -> {block['name']}({json.dumps(block['input'])})")


def run_agent(ticket: str, brain, net: Network, read_only: bool = False,
              approve: Optional[Callable[[Dict[str, Any]], bool]] = None, max_steps: int = 12,
              verbose: bool = True) -> Dict[str, Any]:
    out = print if verbose else (lambda *a, **k: None)
    names = [n for n in tool_defs() if not (read_only and n["name"] == "apply_fix")]
    messages: List[Dict[str, Any]] = [{"role": "user", "content": ticket}]
    out(f"\nTicket: {ticket}")

    for step in range(1, max_steps + 1):
        reply = brain.respond(SYSTEM, messages, names)
        out(f"\n[step {step}]")
        if verbose:
            for b in reply["content"]:
                _show(b, brain.label)
        messages.append({"role": "assistant", "content": reply["content"]})
        if reply["stop_reason"] != "tool_use":
            text = "\n".join(b["text"] for b in reply["content"] if b["type"] == "text")
            return {"answer": text, "steps": step, "messages": messages, "changes": net.changes}

        results = []
        for b in (b for b in reply["content"] if b["type"] == "tool_use"):
            if b["name"] == "apply_fix" and read_only:
                text, err = "Read-only mode: changes are disabled.", True
            elif is_risky(b["name"]) and not (approve and approve(b["input"])):
                text, err = "The operator declined this change. Do not retry it; report it as a recommendation.", True
            else:
                try:
                    text, err = run_tool(net, b["name"], b["input"]), False
                except (KeyError, ValueError, TypeError) as exc:
                    text, err = f"Error: {exc}", True
            out(f"  <- {text[:120]}{'...' if len(text) > 120 else ''}")
            results.append({"type": "tool_result", "tool_use_id": b["id"], "content": text, "is_error": err})
        messages.append({"role": "user", "content": results})   # all results in ONE message

    return {"answer": "[stopped: hit max_steps]", "steps": max_steps, "messages": messages, "changes": net.changes}
