"""Loopback-only dashboard and HTTP API for synthetic incidents."""

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .integrations import Integrations
from .runtime import Conflict, Runtime

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


class Simulation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: Literal["crash", "cpu", "deploy"]
    fault: Literal["none", "timeout", "persistent", "no_logs"] = "none"
    mode: Literal["review", "auto", "diagnose"] = "review"


class OperatorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: Literal["approve", "reject", "resume", "request_check", "take_over"]
    review_id: str | None = Field(default=None, min_length=1, max_length=128)
    tool: str | None = Field(default=None, min_length=1, max_length=64)
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def validate_review(self):
        if (self.command == "request_check") != (self.tool is not None):
            raise ValueError("Only request_check requires a tool.")
        if self.command == "resume" and (self.review_id or self.note):
            raise ValueError("Resume takes no review fields.")
        return self


def create_app(directory=None, integrations=None):
    @asynccontextmanager
    async def lifespan(app):
        if integrations is None:
            load_dotenv(ROOT / ".env")
        folder = directory or Path(os.environ.get("INCIDENT_DATA_DIR") or ROOT / ".data")
        runtime = Runtime(folder, integrations or Integrations.from_env())
        app.state.runtime = runtime
        try:
            yield
        finally:
            runtime.close()

    app = FastAPI(title="Incident Lab", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.method == "POST":
            origin = request.headers.get("origin")
            if origin and origin != f"{request.url.scheme}://{request.headers['host']}":
                return JSONResponse({"detail": "Cross-origin requests are disabled."}, 403)
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "Expected JSON."}, 415)
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": "Unknown incident."}, 404)

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    @app.get("/")
    def home():
        return FileResponse(WEB / "index.html")

    @app.get("/api/settings")
    def settings():
        clients = app.state.runtime.integrations
        return {
            "planner": clients.model_name or "Local rules",
            "pinecone": clients.index is not None,
            "langfuse": clients.tracing,
            "warnings": clients.warnings,
        }

    @app.get("/api/incidents")
    def recent():
        runtime = app.state.runtime
        return [
            {field: state[field] for field in ("id", "alert", "created", "status")}
            for row in runtime.lab.recent()
            if (state := runtime.snapshot(row["id"]))
        ]

    @app.get("/api/reviews")
    def pending_reviews():
        return app.state.runtime.reviews()

    @app.post("/api/incidents", status_code=202)
    def start(body: Simulation):
        return {"id": app.state.runtime.start(**body.model_dump())}

    @app.get("/api/incidents/{key}")
    def read(key: str):
        return app.state.runtime.snapshot(key)

    @app.post("/api/incidents/{key}/decision", status_code=202)
    def decide(key: str, body: OperatorInput):
        app.state.runtime.submit(key, **body.model_dump())
        return {"id": key}

    app.mount("/assets", StaticFiles(directory=WEB), name="assets")
    return app


app = create_app()
