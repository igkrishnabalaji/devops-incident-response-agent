"""Evidence requirements and action policy, independent of the language model."""

from .tools import READS

CAUSES = {
    "crash": ("Application crash", "restart_service"),
    "cpu": ("Worker retry loop saturating CPU", "restart_service"),
    "deploy": ("Faulty deployment", "rollback_deployment"),
}


def supported(evidence):
    health = evidence.get("get_service_health", {})
    logs = evidence.get("fetch_logs", {})
    release = evidence.get("get_deployment_history", {})
    if health.get("status") == "down" and logs.get("exit_code", 0) > 0:
        return "crash"
    if health.get("status") != "up":
        return None
    if (
        health.get("p95_ms", 0) > 500
        and evidence.get("get_cpu_usage", {}).get("percent", 0) >= 90
        and evidence.get("get_memory_usage", {}).get("percent", 100) < 85
        and logs.get("retry_loop")
    ):
        return "cpu"
    if (
        health.get("error_pct", 0) >= 5
        and release.get("changed_recently")
        and release.get("current")
        and release.get("previous")
        and release["current"] != release["previous"]
        and logs.get("failed_version") == release["current"]
        and release.get("current_error_pct", 0) >= 5
        and release.get("previous_error_pct", 100) < 1
    ):
        return "deploy"
    return None


def local_choice(evidence, remaining):
    cause = supported(evidence)
    if cause:
        return cause, "Live observations meet the evidence requirements."
    health = evidence.get("get_service_health", {})
    checks = [
        ("get_service_health", "Check availability, latency and errors."),
        ("search_past_incidents", "Look for a previously verified resolution."),
    ]
    if health.get("status") == "down":
        checks.append(("fetch_logs", "Look for an unexpected worker exit."))
    elif health.get("error_pct", 0) >= 5:
        checks.extend(
            [
                ("get_deployment_history", "Check whether errors are isolated to a release."),
                ("fetch_logs", "Compare the failing version with the latest release."),
            ]
        )
    elif (health.get("p95_ms") or 0) > 500:
        checks.extend(
            [
                ("get_cpu_usage", "High latency warrants a CPU check."),
                ("get_memory_usage", "Check for concurrent memory pressure."),
                ("fetch_logs", "Look for the source of resource saturation."),
            ]
        )
    for name, reason in checks + list(READS.items()):
        if name in remaining:
            return name, reason
    return "escalate", "No remaining checks can confirm the root cause."


def permitted(state):
    cause = supported(state["evidence"])
    if not cause or cause != state.get("cause") or state.get("action") != CAUSES[cause][1]:
        return False
    if state["mode"] not in {"review", "auto"}:
        return False
    return state.get("decision") == "approve" or (
        state["mode"] == "auto" and state["action"] == "restart_service"
    )
