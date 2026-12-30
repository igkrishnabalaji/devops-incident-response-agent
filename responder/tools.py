"""Eight tools bound to one simulated incident. No model-provided target or command."""

from langchain_core.tools import StructuredTool

READS = {
    "get_service_health": "Check availability, error percentage and p95 latency.",
    "fetch_logs": "Read the latest service log event.",
    "get_cpu_usage": "Measure CPU used by the simulated service.",
    "get_memory_usage": "Measure memory used by the simulated service.",
    "get_deployment_history": "Compare the latest release with the previous version.",
    "search_past_incidents": "Find similar verified incidents for this service.",
}
ACTIONS = {
    "restart_service": "Restart this simulated checkout service.",
    "rollback_deployment": "Restore this simulated service to the previous release.",
}


def investigation_tool(lab, integrations, state, name):
    def read(attempt: int) -> dict:
        if name == "search_past_incidents":
            logs = state["evidence"].get("fetch_logs", {})
            query = state["alert"] + " " + logs.get("message", "")
            return integrations.search(lab, query)
        return lab.observe(state["id"], name, attempt)

    return StructuredTool.from_function(read, name=name, description=READS[name])


def change_tool(lab, key, name):
    def execute() -> dict:
        return lab.apply(key, name)

    return StructuredTool.from_function(execute, name=name, description=ACTIONS[name])
