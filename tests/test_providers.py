from unittest.mock import Mock

from langchain_core.callbacks import BaseCallbackHandler

from responder.integrations import Integrations
from responder.runtime import Runtime


def test_langfuse_callback_receives_graph_and_tool_events(tmp_path, monkeypatch):
    from langfuse import langchain

    traces = []
    tools = []

    class Recorder(BaseCallbackHandler):
        def on_chain_start(self, serialized, inputs, **kwargs):
            traces.append(kwargs.get("metadata", {}).get("langfuse_session_id"))

        def on_tool_start(self, serialized, input_str, **kwargs):
            tools.append(serialized["name"])

    monkeypatch.setattr(langchain, "CallbackHandler", Recorder)
    clients = Integrations()
    clients.tracing = True
    runtime = Runtime(tmp_path, clients)
    try:
        key = runtime.start("crash", mode="diagnose")
    finally:
        runtime.close()
    assert key in traces
    assert "get_service_health" in tools and "fetch_logs" in tools


def test_openrouter_structured_response(monkeypatch):
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_openrouter import ChatOpenRouter

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-placeholder")
    monkeypatch.delenv("PINECONE_API_KEY", raising=False)
    monkeypatch.delenv("PINECONE_INDEX_HOST", raising=False)
    call = {
        "name": "Decision",
        "args": {"choice": "fetch_logs", "reason": "Inspect the exit"},
        "id": "fixture",
    }
    message = AIMessage(content="", tool_calls=[call])
    generate = Mock(return_value=ChatResult(generations=[ChatGeneration(message=message)]))
    monkeypatch.setattr(ChatOpenRouter, "_generate", generate)
    clients = Integrations.from_env()
    planner = clients.model.first.bound
    assert planner.request_timeout == 15_000
    assert planner.model_kwargs["retries"] is None
    state = {"alert": "Service down", "evidence": {}, "unavailable": []}
    decision = clients.choose(state, ["fetch_logs", "escalate"])
    assert decision.choice == "fetch_logs"
    assert generate.call_args.kwargs["tools"][0]["function"]["name"] == "Decision"
