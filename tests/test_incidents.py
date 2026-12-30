import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from responder.app import create_app
from responder.integrations import Decision, Integrations
from responder.policy import permitted
from responder.runtime import Conflict, Runtime


def wait(runtime, key):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = runtime.snapshot(key)
        if not state["active"]:
            return state
        time.sleep(0.025)
    pytest.fail("The investigation did not stop")


@pytest.fixture
def runtime(tmp_path):
    service = Runtime(tmp_path, Integrations())
    try:
        yield service
    finally:
        service.close()


@pytest.mark.parametrize("cause", ["deploy", "cpu", "crash"])
def test_read_only(runtime, cause):
    key = runtime.start(cause, mode="diagnose")
    state = wait(runtime, key)
    assert state["cause"] == cause
    assert state["status"] == "diagnosed"
    assert not runtime.lab.get(key)["receipt"]
    assert state["steps"] <= 10
    with pytest.raises(Conflict):
        runtime.submit(key, "approve")


@pytest.mark.parametrize("cause", ["cpu", "crash"])
def test_auto_restart_and_memory(runtime, cause):
    key = runtime.start(cause, mode="auto")
    state = wait(runtime, key)
    assert state["status"] == "resolved"
    assert state["receipt"]["action"] == "restart_service"
    assert len(state["checks"]) == 2 and all(c["ok"] for c in state["checks"])
    other = wait(runtime, runtime.start(cause))
    assert other["status"] == "awaiting_approval"
    assert other["evidence"]["search_past_incidents"]["matches"] == [state["summary"]]
    assert not runtime.lab.get(other["id"])["healthy"]


def test_approval_survives_process_restart(tmp_path):
    first = Runtime(tmp_path, Integrations())
    try:
        key = first.start("deploy", mode="auto")
        state = wait(first, key)
        assert state["status"] == "awaiting_approval"
        assert not first.lab.get(key)["receipt"]
        assert not permitted(state)
        assert not permitted({**state, "decision": "approve", "action": "restart_service"})
    finally:
        first.close()
    second = Runtime(tmp_path, Integrations())
    try:
        with pytest.raises(Conflict):
            second.submit(key, "resume")
        second.submit(key, "approve")
        resolved = wait(second, key)
        assert resolved["status"] == "resolved"
        assert resolved["decision"] == "approve"
        assert resolved["receipt"] == second.lab.apply(key, "rollback_deployment")
        with pytest.raises(Conflict):
            second.submit(key, "approve")
    finally:
        second.close()


def test_rejection_does_not_change_service(runtime):
    key = runtime.start("crash")
    assert wait(runtime, key)["status"] == "awaiting_approval"
    runtime.submit(key, "reject")
    assert wait(runtime, key)["status"] == "escalated"
    assert runtime.lab.get(key)["receipt"] is None


def test_replans_after_failed_reads(runtime):
    key = runtime.start("crash", "no_logs", "auto")
    state = wait(runtime, key)
    assert state["status"] == "escalated"
    assert state["unavailable"] == ["fetch_logs"]
    assert len([e for e in state["events"] if "timed out" in e["detail"]]) == 3
    assert "get_memory_usage" in state["evidence"]
    assert not runtime.lab.get(key)["receipt"]


def test_recovers_from_timeout(runtime):
    state = wait(runtime, runtime.start("cpu", "timeout", "auto"))
    assert state["status"] == "resolved"
    assert any("timed out" in event["detail"] for event in state["events"])


def test_ineffective_action_does_not_become_memory(runtime):
    key = runtime.start("cpu", "persistent", "auto")
    state = wait(runtime, key)
    assert state["status"] == "escalated"
    assert state["checks"][0]["ok"] is False
    assert runtime.lab.get(key)["report"] is None


def test_model_chooses_different_tool_order(runtime):
    choices = ["fetch_logs", "get_service_health", "crash"]
    model = Mock()
    model.invoke.side_effect = [Decision(choice=name, reason="Test decision") for name in choices]
    runtime.integrations.model = model
    state = wait(runtime, runtime.start("crash"))
    assert list(state["evidence"]) == choices[:2]
    assert state["status"] == "awaiting_approval"
    assert not state["offline"]
    initial = json.loads(model.invoke.call_args_list[0].args[0][1][1])
    assert "scenario" not in initial and "restart_service" not in initial["available"]


@pytest.mark.parametrize("failure", [TimeoutError(), Decision(choice="deploy", reason="Guess")])
def test_bad_model_outputs_cannot_bypass_evidence(runtime, failure):
    runtime.integrations.model = Mock()
    runtime.integrations.model.invoke.side_effect = [failure]
    state = wait(runtime, runtime.start("crash"))
    assert state["offline"] and state["cause"] == "crash"
    assert state["status"] == "awaiting_approval" and "receipt" not in state


def test_pinecone_documents_and_local_fallback(runtime):
    index = Mock()
    documents = index.documents
    documents.search.return_value.matches = [{"chunk_text": "Verified earlier incident"}]
    runtime.integrations.index = index
    state = wait(runtime, runtime.start("crash", mode="auto"))
    assert state["status"] == "resolved"
    assert state["evidence"]["search_past_incidents"]["matches"] == ["Verified earlier incident"]
    search = documents.search.call_args.kwargs
    clause = search["score_by"][0]
    assert clause["type"] == "embed" and clause["fields"] == ["chunk_text"]
    assert clause["query"].strip() == "Service unavailable"
    assert search["include_fields"] == ["chunk_text"]
    assert search["filter"] == {"service": {"$eq": "checkout-api"}}
    write = documents.upsert.call_args.kwargs
    assert write["namespace"] == search["namespace"] == runtime.integrations.namespace
    assert write["documents"] == [
        {
            "_id": state["id"],
            "service": "checkout-api",
            "title": "checkout-api",
            "chunk_text": state["summary"],
        }
    ]
    index.upsert_records.assert_not_called()
    documents.search.side_effect = TimeoutError()
    documents.upsert.side_effect = TimeoutError()
    second = wait(runtime, runtime.start("crash", mode="auto"))
    assert second["evidence"]["search_past_incidents"]["matches"] == [state["summary"]]
    assert "Pinecone unavailable" in second["events"][-1]["detail"]


def test_pinecone_contract_and_local_fallback(runtime):
    runtime.integrations.legacy_records = True
    index = Mock()
    index.search.return_value.result.hits = [SimpleNamespace(fields={"text": "Sample report"})]
    runtime.integrations.index = index
    first = wait(runtime, runtime.start("cpu", mode="auto"))
    assert first["evidence"]["search_past_incidents"]["matches"] == ["Sample report"]
    assert index.upsert_records.call_args.kwargs["records"][0]["_id"] == first["id"]
    index.search.side_effect = TimeoutError()
    index.upsert_records.side_effect = TimeoutError()
    second = wait(runtime, runtime.start("cpu", mode="auto"))
    assert second["evidence"]["search_past_incidents"]["matches"] == [first["summary"]]
    assert "Pinecone unavailable" in second["events"][-1]["detail"]


def test_resume_after_failure_before_report(runtime, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(runtime.integrations, "save", Mock(side_effect=OSError("disk error")))
        key = runtime.start("cpu", mode="auto")
        paused = wait(runtime, key)
        assert paused["status"] == "paused"
    runtime.submit(key, "resume")
    final = wait(runtime, key)
    assert final["status"] == "resolved"
    assert final["receipt"] == paused["receipt"]
    assert sum(e["title"] == "Sandbox change applied" for e in final["events"]) == 1


def test_api(tmp_path):
    app = create_app(tmp_path, Integrations())
    with TestClient(app, base_url="http://localhost") as client:
        path = "/api/incidents"
        assert client.get("/").status_code == 200
        assert client.get("/assets/lab.js").status_code == 200
        assert client.get(path + "/unknown").status_code == 404
        assert client.post(path, json={"scenario": "unknown"}).status_code == 422
        assert client.post(path, json={"scenario": "cpu", "target": "prod"}).status_code == 422
        assert (
            client.post(
                path, json={"scenario": "cpu"}, headers={"origin": "https://other.invalid"}
            ).status_code
            == 403
        )
        key = client.post(path, json={"scenario": "deploy"}).json()["id"]
        assert wait(app.state.runtime, key)["status"] == "awaiting_approval"
        assert client.get(path).json()[0]["id"] == key
        url = f"{path}/{key}/decision"
        assert client.post(url, json={"command": "approve"}).status_code == 202
        wait(app.state.runtime, key)
        assert client.get(f"{path}/{key}").json()["status"] == "resolved"
        assert client.post(url, json={"command": "approve"}).status_code == 409


def test_human_check_restart_and_reapproval(tmp_path):
    first = Runtime(tmp_path, Integrations())
    note = "Confirm CPU before changing the release."
    try:
        key = first.start("deploy", mode="auto")
        proposal = wait(first, key)
        token = proposal["review_id"]
        assert first.reviews()[0]["review_id"] == token
        assert "get_cpu_usage" in proposal["review_tools"]
        assert "get_cpu_usage" not in proposal["evidence"]
        first.submit(key, "request_check", tool="get_cpu_usage", review_id=token, note=note)
        updated = wait(first, key)
        assert updated["status"] == "awaiting_approval"
        assert updated["review_id"] != token
        assert updated["reviews"][0]["note"] == note
        assert updated["evidence"]["get_cpu_usage"] == {"percent": 28}
        assert "get_cpu_usage" not in updated["review_tools"]
        assert first.lab.get(key)["receipt"] is None
        # Keep operator text out of the graph and callback inputs.
        checkpoint = first.graph.get_state({"configurable": {"thread_id": key}})
        assert note not in str(checkpoint.values)
        for _ in range(51):
            first.lab.create("cpu", mode="diagnose")
    finally:
        first.close()
    second = Runtime(tmp_path, Integrations())
    try:
        current = second.snapshot(key)
        assert current["review_id"] == updated["review_id"]
        assert current["reviews"][0]["note"] == note
        assert [item["id"] for item in second.reviews()] == [key]
        for stale in [None, token, "wrong"]:
            with pytest.raises(Conflict):
                second.submit(key, "approve", review_id=stale)
        assert second.lab.get(key)["receipt"] is None
        second.submit(key, "approve", review_id=current["review_id"], note="OK")
        done = wait(second, key)
        assert done["status"] == "resolved"
        assert [r["command"] for r in done["reviews"]] == ["request_check", "approve"]
        assert done["reviews"][-1]["note"] == "OK"
        assert second.reviews() == []
        assert note not in second.lab.get(key)["report"]
    finally:
        second.close()


def test_follow_up_never_changes_service_on_missing_evidence(runtime, monkeypatch):
    key = runtime.start("crash")
    first = wait(runtime, key)
    assert "fetch_logs" in first["evidence"]
    monkeypatch.setattr(runtime.lab, "observe", Mock(side_effect=TimeoutError()))
    runtime.submit(key, "request_check", review_id=first["review_id"], tool="fetch_logs")
    end = wait(runtime, key)
    assert end["status"] == "escalated"
    assert "fetch_logs" not in end["evidence"]
    assert end["unavailable"] == ["fetch_logs"]
    assert not runtime.lab.get(key)["receipt"]
    assert not runtime.reviews()


def test_bounded_checks_and_manual_takeover(runtime):
    key = runtime.start("crash")
    state = wait(runtime, key)
    for tool in ["get_cpu_usage", "get_memory_usage", "get_service_health"]:
        runtime.submit(key, "request_check", review_id=state["review_id"], tool=tool)
        state = wait(runtime, key)
        assert state["status"] == "awaiting_approval"
        assert tool not in state["review_tools"]
    assert state["review_tools"] == {}
    with pytest.raises(Conflict):
        runtime.submit(key, "request_check", review_id=state["review_id"], tool="fetch_logs")
    runtime.submit(key, "take_over", review_id=state["review_id"], note="Investigating offline")
    final = wait(runtime, key)
    assert final["status"] == "manual" and final["decision"] == "take_over"
    assert final["reviews"][-1]["note"] == "Investigating offline"
    assert not runtime.lab.get(key)["receipt"]
    assert not runtime.reviews()
    for command in ["approve", "resume"]:
        with pytest.raises(Conflict):
            runtime.submit(key, command, review_id=state["review_id"])


def test_review_api_and_wrong_incident(tmp_path):
    app = create_app(tmp_path, Integrations())
    with TestClient(app, base_url="http://localhost") as client:
        runtime = app.state.runtime
        key = runtime.start("cpu")
        other = runtime.start("deploy")
        old = wait(runtime, key)["review_id"]
        wrong = wait(runtime, other)["review_id"]
        assert len(client.get("/api/reviews").json()) == 2
        url = f"/api/incidents/{key}/decision"
        for command in ("approve", "reject", "take_over"):
            assert (
                client.post(url, json={"command": command, "review_id": wrong}).status_code == 409
            )
        assert client.post(url, json={"command": "resume"}).status_code == 409
        assert client.post(url, json={"command": "approve", "note": "a" * 501}).status_code == 422
        assert client.post(url, json={"command": "request_check"}).status_code == 422
        body = {"command": "request_check", "review_id": old, "tool": "restart_service"}
        assert client.post(url, json=body).status_code == 409
        body["tool"] = "get_deployment_history"
        assert client.post(url, json=body).status_code == 202
        updated = wait(runtime, key)
        assert updated["status"] == "awaiting_approval"
        assert client.post(url, json=body).status_code == 409
        reject = {"command": "reject", "review_id": updated["review_id"], "note": "Stop here."}
        assert client.post(url, json=reject).status_code == 202
        final = wait(runtime, key)
        assert final["status"] == "escalated"
        assert final["reviews"][-1]["note"] == "Stop here."
        assert client.get("/api/reviews").json()[0]["id"] == other
        assert not runtime.lab.get(key)["receipt"]
