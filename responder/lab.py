"""A separate, durable simulated service per incident. No access to the host OS."""

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SERVICE = "checkout-api"
SCENARIOS = {
    "crash": "Service unavailable",
    "cpu": "Slow checkout requests",
    "deploy": "Elevated HTTP 500 rate",
}
HEALTHY = {
    "get_service_health": {"status": "up", "error_pct": 0.2, "p95_ms": 125},
    "get_cpu_usage": {"percent": 28},
    "get_memory_usage": {"percent": 51},
    "fetch_logs": {"message": "Requests completing normally"},
    "get_deployment_history": {"current": "2.4.0", "previous": "2.3.9", "changed_recently": False},
}
FAULTS = {
    "crash": {
        "get_service_health": {"status": "down", "error_pct": 100, "p95_ms": None},
        "fetch_logs": {"message": "Worker terminated unexpectedly", "exit_code": 1},
        "get_cpu_usage": {"percent": 0},
        "get_memory_usage": {"percent": 0},
    },
    "cpu": {
        "get_service_health": {"status": "up", "error_pct": 1, "p95_ms": 3200},
        "get_cpu_usage": {"percent": 98},
        "fetch_logs": {"message": "Background worker stuck in retry loop", "retry_loop": True},
    },
    "deploy": {
        "get_service_health": {"status": "up", "error_pct": 42, "p95_ms": 440},
        "fetch_logs": {"message": "HTTP 500 on version 2.4.1", "failed_version": "2.4.1"},
        "get_deployment_history": {
            "current": "2.4.1",
            "previous": "2.4.0",
            "changed_recently": True,
            "current_error_pct": 42,
            "previous_error_pct": 0.2,
        },
    },
}


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


class Lab:
    def __init__(self, path: Path):
        self.path = path
        with self.db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS incidents (
                    id TEXT PRIMARY KEY, created TEXT, scenario TEXT, fault TEXT, mode TEXT,
                    healthy INTEGER DEFAULT 0, receipt TEXT, report TEXT
                );
                CREATE TABLE IF NOT EXISTS review_notes (
                    incident TEXT, review_id TEXT, note TEXT NOT NULL,
                    PRIMARY KEY (incident, review_id)
                );
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, scenario, fault="none", mode="review"):
        if scenario not in SCENARIOS or fault not in {"none", "timeout", "persistent", "no_logs"}:
            raise ValueError("Unsupported simulation")
        key = uuid.uuid4().hex
        with self.db() as db:
            db.execute(
                "INSERT INTO incidents (id,created,scenario,fault,mode) VALUES (?,?,?,?,?)",
                (key, now(), scenario, fault, mode),
            )
        return key

    def get(self, key):
        with self.db() as db:
            row = db.execute("SELECT * FROM incidents WHERE id=?", (key,)).fetchone()
        if not row:
            raise KeyError(key)
        return dict(row)

    def recent(self):
        with self.db() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,created,scenario FROM incidents ORDER BY rowid DESC LIMIT 50"
                )
            ]

    def review_candidates(self):
        with self.db() as db:
            return [
                row["id"]
                for row in db.execute(
                    "SELECT id FROM incidents WHERE receipt IS NULL AND mode != 'diagnose'"
                )
            ]

    def set_note(self, key, review_id, note):
        # Free text stays local, outside graph inputs, callbacks and model prompts.
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO review_notes VALUES (?,?,?)", (key, review_id, note))

    def notes(self, key):
        with self.db() as db:
            return dict(
                db.execute("SELECT review_id,note FROM review_notes WHERE incident=?", (key,))
            )

    def observe(self, key, tool, attempt=1):
        row = self.get(key)
        timeout = row["fault"] == "no_logs" or (row["fault"] == "timeout" and attempt == 1)
        if tool == "fetch_logs" and not row["healthy"] and timeout:
            raise TimeoutError("Simulated log collector timeout")
        readings = {} if row["healthy"] else FAULTS[row["scenario"]]
        return dict(readings.get(tool, HEALTHY[tool]))

    def apply(self, key, action):
        # A change and its receipt commit together. Replaying a graph node is safe.
        if action not in {"restart_service", "rollback_deployment"}:
            raise ValueError("Unknown operation")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM incidents WHERE id=?", (key,)).fetchone()
            if row["receipt"]:
                receipt = json.loads(row["receipt"])
                if receipt["action"] != action:
                    raise ValueError("Conflicting operation")
                return receipt
            expected = "rollback_deployment" if row["scenario"] == "deploy" else "restart_service"
            fixed = action == expected and row["fault"] != "persistent"
            receipt = {"action": action, "at": now(), "id": uuid.uuid4().hex}
            db.execute(
                "UPDATE incidents SET healthy=?,receipt=? WHERE id=?",
                (fixed, json.dumps(receipt), key),
            )
            return receipt

    def remember(self, key, text):
        with self.db() as db:
            db.execute("UPDATE incidents SET report=? WHERE id=?", (text, key))

    def search(self, query):
        with self.db() as db:
            reports = db.execute(
                "SELECT report FROM incidents WHERE report IS NOT NULL ORDER BY rowid DESC LIMIT 200"
            ).fetchall()
        words = set(query.lower().split())

        def score(text):
            return len(words.intersection(text.lower().split()))

        matches = sorted({r["report"] for r in reports}, key=score, reverse=True)
        return [text for text in matches if score(text) >= 2][:3]
