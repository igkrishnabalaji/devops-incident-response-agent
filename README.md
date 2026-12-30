# Incident Lab

A single-user DevOps incident response MVP built with LangGraph, LangChain tools and FastAPI.
Three simulated failures affect isolated copies of a checkout API. No production credentials,
Docker daemon, shell commands or real deployments are involved.

## Start on Windows

Use Python 3.12 and uv. From PowerShell in the project directory, run

```powershell
uv sync --locked
uv run --locked python -m uvicorn responder.app:app --host 127.0.0.1 --port 8765
```

Open [Incident Lab](http://127.0.0.1:8765/) or the [API explorer](http://127.0.0.1:8765/docs).
Stop with Ctrl+C. Use one Uvicorn worker. The in-process worker registry and human approval UI
are for a local operator. There is no user authentication. Keep this bound to loopback.

## First investigation

1. Leave **Faulty deployment** and **Review every change** selected. Click **Run simulation**.
2. Inspect the timeline. Compare the HTTP 500s on 2.4.1 with the previous release and log entry.
3. Stop and restart the server if you want to test persistence. Open the same incident.
4. Click **Approve change**. The simulator rolls back only that copy. The agent checks health,
   error rate, p95 latency, CPU and memory twice before recording a verified resolution.
5. Run the same scenario again and inspect **Evidence and verification data** for prior cases.
   With a model enabled, the model decides whether to look up history.

| Try | Expect with the built-in planner |
| --- | --- |
| Application crash + Read-only diagnosis | Worker exit evidence and a restart suggestion, with no change |
| High CPU usage + Auto-approve restarts | CPU, memory and worker logs support a restart, then verification |
| Faulty deployment + Auto-approve restarts | Still waits for a human before rollback |
| First log read times out | Retry with backoff, then continue |
| Log collector offline | Exhaust log retries, check alternatives and escalate |
| Fix does not recover service | Escalate after verification. No success memory |
| Request check | Run one read-only tool and return to human review if the proposal still holds |
| Reject | Escalate without executing a change |
| Take over | End automation and leave the incident with the operator |

Escalation records a local handoff with a reason and timeline. It does not send a page or open
an external ticket. The latest 50 incidents are listed. A paused run can resume from its checkpoint.

## Human review

Use **Review every change** (the default) to pause before a restart or rollback. **Pending reviews**
lists open decisions across incidents, including those outside the history window. When the dashboard
opens it selects the oldest pending decision. Pending reviews survive a server restart.

Inspect the service readings, diagnosis, proposed change and timeline. Add an optional note of up to
500 characters, then choose one of four actions.

- **Approve change** authorizes the displayed action once. The agent verifies recovery afterward.
- **Request check** runs the selected read-only tool. You can request up to three different checks
  per incident, including refreshing earlier readings. The agent pauses again with the result.
  If the evidence no longer supports the change, the agent escalates instead.
- **Reject** declines the change and escalates the incident.
- **Take over** records that you are handling the incident manually. The agent stops. The sandbox
  does not grant shell access or perform a manual fix for you.

Operator decisions are timestamped. Submitted notes stay in local SQLite, outside graph traces,
model prompts and Pinecone summaries. Notes are visible to anyone with dashboard access.
This is a single-operator simulator with no sign-in or identity verification.

## Enable the optional services

Copy `.env.example` to `.env` and fill in the integrations you want. Restart the process after edits.
The dashboard reports configured providers. A configured provider can still fail during a call.
Use a dedicated test namespace and synthetic data. Remote providers receive incident data when
enabled, and API calls can incur charges. Keep secrets out of source control.

| Integration | Configuration |
| --- | --- |
| Mistral via OpenRouter | Set `OPENROUTER_API_KEY`. `OPENROUTER_MODEL` defaults to `mistralai/mistral-small-3.2-24b-instruct`. Use a model that supports tool calls. |
| Pinecone | Set `PINECONE_API_KEY` and `PINECONE_INDEX_HOST` for an existing document index with integrated embedding on `chunk_text` (for example `llama-text-embed-v2`). The default is `PINECONE_API=documents`. For a legacy integrated index mapped to `text`, use `PINECONE_API=records`. Use a dedicated `PINECONE_NAMESPACE`. The app never creates an index. |
| Langfuse | Set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` for the same project and region. Graph and tool traces use the incident ID as the session ID. |

Without credentials, local rules select checks from the evidence, SQLite ranks past reports by
word overlap, and the timeline provides a local trace. The offline planner does not call an LLM.
A model timeout, invalid selection or unsupported diagnosis switches the run to local rules.
A Pinecone outage falls back to local history. Only verified summaries are written to memory.

## Implementation

- `responder/graph.py` runs a bounded plan → read → replan loop. A model can choose an unused
  investigation tool, propose a diagnosis, or escalate. The underlying scenario label never
  enters the planning prompt.
- `responder/policy.py` checks fresh evidence and maps a supported diagnosis to one allowed
  action. Read-only mode never executes changes. Review mode pauses with a LangGraph interrupt.
  Automatic mode permits sandbox restarts only. Replaying an action returns the same receipt.
- `responder/tools.py` exposes health, logs, CPU, memory, releases and historical search as
  LangChain tools. Restart and rollback are bound to the current incident after authorization.
- `responder/lab.py` models deterministic telemetry and change outcomes. Two samples 200 ms
  apart are a demo verification window. They do not establish production stability.
- `responder/runtime.py` uses a dedicated LangGraph thread per incident and durable SQLite
  checkpoints. The default files live under `.data/`. Override with `INCIDENT_DATA_DIR`.
- `responder/app.py` serves the dashboard and JSON API. The API accepts scenario names only,
  never arbitrary commands, hosts, real telemetry or credentials.

The graph allows at most ten planning decisions, three attempts per transient read failure,
and one change per incident. A failed change hands off to the operator.

## API

| Method | Path | Body or result |
| --- | --- | --- |
| POST | `/api/incidents` | `{"scenario":"deploy","mode":"review","fault":"none"}` returns an ID |
| GET | `/api/incidents/{id}` | Poll until `active` is false. Inspect status, evidence, timeline and checks. |
| GET | `/api/reviews` | All pending human reviews, oldest incident first |
| POST | `/api/incidents/{id}/decision` | Submit a human decision or resume an interrupted run |
| GET | `/api/incidents` | Recent investigations |
| GET | `/api/settings` | Configured providers without credentials |

Scenarios are `crash`, `cpu` and `deploy`. Modes are `review`, `diagnose` and `auto`.
Faults are `none`, `timeout`, `no_logs` and `persistent`. Resume is for interrupted execution.
For a pending review, use the latest `review_id` from the incident and choose a tool from
`review_tools` when requesting more evidence. For example, a follow-up request can use

```json
{"command":"request_check","review_id":"<current review_id>","tool":"get_cpu_usage","note":"Check load before restarting."}
```

After the check, fetch the new `review_id` before sending `approve`, `reject`, `take_over` or another
`request_check`. Only `request_check` accepts a tool. Stale or conflicting decisions return HTTP 409.
Older clients can omit `review_id` only for an initial approve or reject. The dashboard always sends it.
Use `{"command":"resume"}` only for a paused run. It cannot release a human review.

## Run checks

```powershell
uv run --locked python -m pytest -q
uv run --locked ruff check responder tests
uv run --locked ruff format --check responder tests
```

Tests use temporary databases and offline doubles for remote calls. No paid API access is required.
