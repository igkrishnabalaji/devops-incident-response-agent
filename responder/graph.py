"""Bounded investigation, review, act and verify loop."""

import sqlite3
import time
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .lab import SERVICE, now
from .policy import CAUSES, local_choice, permitted, supported
from .tools import READS, change_tool, investigation_tool

MAX_STEPS = 10
MAX_READ_ATTEMPTS = 3
MAX_REVIEW_CHECKS = 3
TOOL_ERRORS = (OSError, sqlite3.Error, ValueError, RuntimeError, KeyError, TypeError)


class Incident(TypedDict, total=False):
    id: str
    alert: str
    mode: str
    status: str
    events: list[dict]
    evidence: dict
    unavailable: list[str]
    steps: int
    choice: str
    cause: str
    action: str
    decision: str
    reviews: list[dict]
    receipt: dict
    checks: list[dict]
    summary: str
    offline: bool


def event(state, title, detail, kind="info"):
    return state["events"] + [{"at": now(), "title": title, "detail": detail, "kind": kind}]


def initial(key, alert, mode):
    return Incident(
        id=key,
        alert=alert,
        mode=mode,
        status="investigating",
        evidence={},
        unavailable=[],
        steps=0,
        events=event({"events": []}, "Alert received", f"{SERVICE} · {alert}"),
    )


def escalate(state, reason):
    return {
        "status": "escalated",
        "summary": reason,
        "events": event(state, "Handed to operator", reason, "warn"),
    }


def review_tools(state):
    requested = [r["tool"] for r in state.get("reviews", []) if r["command"] == "request_check"]
    if len(requested) >= MAX_REVIEW_CHECKS:
        return {}
    return {name: description for name, description in READS.items() if name not in requested}


def build_graph(lab, integrations, checkpointer):
    def plan(state):
        if state["steps"] >= MAX_STEPS:
            return escalate(state, "Investigation budget exhausted.")
        evidence = state["evidence"]
        remaining = [n for n in READS if n not in evidence and n not in state["unavailable"]]
        choice, reason = local_choice(evidence, remaining)
        planner = "Local rules"
        offline = state.get("offline", False)
        if integrations.model is not None and not offline:
            try:
                options = [*remaining, *CAUSES, "escalate"]
                decision = integrations.choose(state, options)
                if decision.choice not in options or (
                    decision.choice in CAUSES and decision.choice != supported(evidence)
                ):
                    raise ValueError("Repeated check or unsupported diagnosis")
                choice, reason = decision.choice, decision.reason
                planner = "OpenRouter"
            except Exception:  # noqa: BLE001 - SDK and output parser failures share a safe fallback
                offline = True
                planner = "Local fallback"
                reason = "Model failed or proposed an invalid step. " + reason
        if choice == "escalate":
            return escalate(state, reason)
        return {
            "choice": choice,
            "steps": state["steps"] + 1,
            "offline": offline,
            "events": event(state, f"{planner} · {choice}", reason, "plan"),
        }

    def route(state):
        if state["status"] == "escalated":
            return END
        return "investigate" if state["choice"] in READS else "policy"

    def investigate(state):
        name = state["choice"]
        tool = investigation_tool(lab, integrations, state, name)
        events = state["events"]
        for attempt in range(1, MAX_READ_ATTEMPTS + 1):
            try:
                result = tool.invoke({"attempt": attempt})
                if name == "search_past_incidents":
                    detail = f"{len(result['matches'])} similar incidents · {result['source']}"
                else:
                    detail = " · ".join(f"{k}: {v}" for k, v in result.items())
                return {
                    "evidence": {**state["evidence"], name: result},
                    "events": event({"events": events}, name, detail, "tool"),
                }
            except (TimeoutError, ConnectionError):
                events = event(
                    {"events": events},
                    name,
                    f"Read timed out on attempt {attempt}/{MAX_READ_ATTEMPTS}.",
                    "warn",
                )
                if attempt < MAX_READ_ATTEMPTS:
                    time.sleep(0.1 * 2 ** (attempt - 1))
            except TOOL_ERRORS:
                events = event({"events": events}, name, "Read failed. Replanning.", "warn")
                break
        return {"unavailable": state["unavailable"] + [name], "events": events}

    def policy(state):
        cause = supported(state["evidence"])
        if not cause or cause != state["choice"]:
            return escalate(state, "Insufficient evidence for a change.")
        label, action = CAUSES[cause]
        update = {"cause": cause, "action": action}
        if state["mode"] == "diagnose":
            update.update(status="diagnosed", summary=f"{label}. Suggested action: {action}.")
        elif permitted({**state, **update}):
            update.update(status="remediating", decision="auto")
        else:
            update.update(status="awaiting_approval")
        update["events"] = event(state, label, f"Proposed action · {action}", "diagnosis")
        return update

    def review(state):
        # A replay resumes here. All external changes are in a later node.
        reply = interrupt(
            {
                "incident": state["id"],
                "service": SERVICE,
                "action": state["action"],
                "cause": CAUSES[state["cause"]][0],
                "evidence": state["evidence"],
                "tools": review_tools(state),
            }
        )
        # Also accept an older checkpoint that resumed with a plain approve/reject string.
        if isinstance(reply, str):
            reply = {"command": reply}
        decision = reply["command"]
        record = {
            "at": now(),
            "review_id": reply.get("review_id"),
            "action": state["action"],
            "command": decision,
            "tool": reply.get("tool"),
        }
        result = {"reviews": [*state.get("reviews", []), record], "decision": decision}
        if decision == "request_check" and record["tool"] in review_tools(state):
            return {
                **result,
                "status": "investigating",
                "events": event(state, "Operator requested evidence", record["tool"], "review"),
            }
        if decision == "take_over":
            reason = "The operator took over. Automated changes have stopped."
            return {
                **result,
                "status": "manual",
                "summary": reason,
                "events": event(state, "Manual takeover", reason, "review"),
            }
        if decision != "approve":
            return {**result, **escalate(state, "Operator declined the change. No action taken.")}
        return {
            **result,
            "status": "remediating",
            "events": event(state, "Operator approved", state["action"]),
        }

    def follow_up(state):
        # A human request authorizes one read only. Never use a stale value on a failed refresh.
        name = state["reviews"][-1]["tool"]
        evidence = {k: v for k, v in state["evidence"].items() if k != name}
        unavailable = [tool for tool in state["unavailable"] if tool != name]
        request = {**state, "choice": name, "evidence": evidence, "unavailable": unavailable}
        update = {"evidence": evidence, "unavailable": unavailable, **investigate(request)}
        if supported(update["evidence"]) != state["cause"]:
            return {
                **update,
                **escalate({**state, **update}, "The new evidence no longer supports the change."),
            }
        return {**update, "status": "awaiting_approval"}

    def execute(state):
        if not permitted(state):
            return escalate(state, "Authorization check failed.")
        try:
            receipt = change_tool(lab, state["id"], state["action"]).invoke({})
        except TOOL_ERRORS:
            return escalate(state, "Action outcome unknown. Inspect the simulator before retrying.")
        return {
            "receipt": receipt,
            "status": "verifying",
            "events": event(state, "Sandbox change applied", receipt["action"], "tool"),
        }

    def verify(state):
        checks = []
        try:
            for sample in range(2):
                if sample:
                    time.sleep(0.2)
                readings = {}
                for name in ("get_service_health", "get_cpu_usage", "get_memory_usage"):
                    tool = investigation_tool(lab, integrations, state, name)
                    readings[name] = tool.invoke({"attempt": 1})
                health = readings["get_service_health"]
                ok = (
                    health["status"] == "up"
                    and health["error_pct"] < 1
                    and health["p95_ms"] < 500
                    and readings["get_cpu_usage"]["percent"] < 85
                    and readings["get_memory_usage"]["percent"] < 85
                )
                checks.append({"ok": ok, "at": now(), **readings})
                if not ok:
                    return {
                        **escalate(state, "Service still unhealthy after the change."),
                        "checks": checks,
                    }
        except TOOL_ERRORS:
            return {**escalate(state, "Could not verify recovery."), "checks": checks}
        return {
            "checks": checks,
            "events": event(
                state,
                "Recovery verified",
                "Two healthy samples across availability, errors, latency, CPU and memory.",
                "ok",
            ),
        }

    def report(state):
        summary = (
            f"{state['alert']} · {CAUSES[state['cause']][0]}. "
            f"Verified recovery after {state['action']}."
        )
        memory = integrations.save(lab, state["id"], summary)
        return {
            "status": "resolved",
            "summary": summary,
            "events": event(state, "Incident resolved", memory, "ok"),
        }

    graph = StateGraph(Incident)
    for fn in (plan, investigate, policy, review, follow_up, execute, verify, report):
        graph.add_node(fn)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", route, ["investigate", "policy", END])
    graph.add_edge("investigate", "plan")
    graph.add_conditional_edges(
        "policy",
        lambda s: s["status"],
        {
            "awaiting_approval": "review",
            "remediating": "execute",
            "diagnosed": END,
            "escalated": END,
        },
    )
    graph.add_conditional_edges(
        "review",
        lambda s: s["status"],
        {"remediating": "execute", "investigating": "follow_up", "manual": END, "escalated": END},
    )
    graph.add_conditional_edges(
        "follow_up", lambda s: s["status"], {"awaiting_approval": "review", "escalated": END}
    )
    for node, next_node in [("execute", "verify"), ("verify", "report")]:
        graph.add_conditional_edges(
            node, lambda s: s["status"] == "escalated", {True: END, False: next_node}
        )
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)
