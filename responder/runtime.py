"""One local worker per active incident, with durable LangGraph checkpoints."""

import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .graph import build_graph, initial, review_tools
from .lab import SCENARIOS, Lab
from .policy import CAUSES

logger = logging.getLogger(__name__)


class Conflict(Exception):
    pass


def config(key):
    return {"configurable": {"thread_id": key}, "recursion_limit": 40}


class Runtime:
    def __init__(self, directory: Path, integrations):
        directory.mkdir(parents=True, exist_ok=True)
        self.lab = Lab(directory / "lab.sqlite")
        self.integrations = integrations
        self.connection = sqlite3.connect(directory / "checkpoints.sqlite", check_same_thread=False)
        self.graph = build_graph(self.lab, integrations, SqliteSaver(self.connection))
        self.lock = threading.RLock()
        self.active = set()
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="incident")
        # Rebuild the queue from durable interrupts, even outside the recent history window.
        self.pending = {}
        for key in self.lab.review_candidates():
            self._index_review(key)

    def _index_review(self, key):
        snapshot = self.graph.get_state(config(key))
        if snapshot.interrupts:
            state = snapshot.values
            self.pending[key] = {
                "id": key,
                "alert": state["alert"],
                "action": state["action"],
                "created": self.lab.get(key)["created"],
                "review_id": snapshot.interrupts[0].id,
            }

    def reviews(self):
        with self.lock:
            return sorted(self.pending.values(), key=lambda item: item["created"])

    def close(self):
        self.pool.shutdown(wait=True)
        self.connection.close()

    def start(self, scenario, fault="none", mode="review"):
        key = self.lab.create(scenario, fault, mode)
        self.submit(key, "resume")
        return key

    def snapshot(self, key):
        row = self.lab.get(key)
        with self.lock:
            snapshot = self.graph.get_state(config(key))
            active = key in self.active
        current = snapshot.values or initial(key, SCENARIOS[row["scenario"]], row["mode"])
        result = {
            **current,
            "created": row["created"],
            "active": active,
            "diagnosis": CAUSES.get(current.get("cause"), (None,))[0],
        }
        if not active and (not snapshot.values or (snapshot.next and not snapshot.interrupts)):
            result["status"] = "paused"
        if not active and snapshot.interrupts:
            result["review_id"] = snapshot.interrupts[0].id
            result["review_tools"] = review_tools(current)
        if current.get("reviews"):
            notes = self.lab.notes(key)
            result["reviews"] = [
                {**item, "note": notes.get(item["review_id"], "")} for item in current["reviews"]
            ]
        return result

    def submit(self, key, command, *, review_id=None, tool=None, note=""):
        with self.lock:
            if key in self.active:
                raise Conflict("The investigation is running.")
            row = self.lab.get(key)
            snapshot = self.graph.get_state(config(key))
            if command == "resume":
                if snapshot.values and (snapshot.interrupts or not snapshot.next):
                    raise Conflict("There is no interrupted execution to resume.")
                payload = (
                    None
                    if snapshot.values
                    else initial(key, SCENARIOS[row["scenario"]], row["mode"])
                )
            elif (
                command in {"approve", "reject", "request_check", "take_over"}
                and snapshot.interrupts
            ):
                current_id = snapshot.interrupts[0].id
                # Existing API clients can approve/reject an initial proposal without a token.
                legacy = (
                    review_id is None
                    and command in {"approve", "reject"}
                    and not snapshot.values.get("reviews")
                )
                if not legacy and review_id != current_id:
                    raise Conflict("This review has changed. Reload the latest evidence.")
                if command == "request_check" and tool not in review_tools(snapshot.values):
                    raise Conflict("This check is unavailable. Review the current proposal.")
                if command != "request_check" and tool is not None:
                    raise Conflict("Only a check request accepts a tool.")
                self.lab.set_note(key, current_id, note.strip())
                payload = Command(
                    resume={"command": command, "review_id": current_id, "tool": tool}
                )
            else:
                raise Conflict("No pending approval for this incident.")
            self.pending.pop(key, None)
            self.active.add(key)
            self.pool.submit(self._run, key, payload)

    def _run(self, key, payload):
        try:
            settings = {
                **config(key),
                "callbacks": self.integrations.callbacks(),
                "metadata": {"langfuse_session_id": key},
                "run_name": "Incident response",
            }
            self.graph.invoke(payload, settings)
        except Exception as exc:  # noqa: BLE001 - final worker boundary, retain last checkpoint
            # Keep provider payloads and credentials out of logs.
            logger.error("Incident %s paused after %s", key, type(exc).__name__)
        finally:
            with self.lock:
                self.active.discard(key)
                self._index_review(key)
