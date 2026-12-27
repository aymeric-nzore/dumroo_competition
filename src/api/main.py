"""FastAPI endpoints for deterministic counts and validated natural-language queries."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from typing import Any, Iterator

import duckdb
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

from ..agent.query_graph import (
    PRIVACY_GATE_MESSAGE,
    create_query_graph,
    execute_clinical_query,
    privacy_gate_error,
)
from ..config import get_duckdb_path, get_google_api_key
from ..pipeline.metrics import RESEARCH_QUESTION_SQL, build_audit_report
from ..schemas.query_spec import ClinicalQuerySpec

app = FastAPI(title="Dumroo Clinical Platform")
frontend_origins = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_URL", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)
app.state.db_path = None
app.state.llm = None
app.state.query_graph_factory = create_query_graph


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1)


def _database_path() -> Path:
    configured = getattr(app.state, "db_path", None)
    return Path(configured) if configured else get_duckdb_path()


@contextmanager
def _db_connection() -> Iterator[duckdb.DuckDBPyConnection]:
    try:
        connection = duckdb.connect(str(_database_path()), read_only=True)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    try:
        yield connection
    finally:
        connection.close()


def _enforce_privacy_gate(count: int) -> None:
    error = privacy_gate_error(count)
    if error:
        raise HTTPException(status_code=403, detail=error)


def _count_response(count: int) -> dict[str, int]:
    _enforce_privacy_gate(count)
    return {"count": count, "patient_count": count}


@app.get("/health")
def health() -> dict[str, Any]:
    required_tables = {
        "patients_anon",
        "conditions_anon",
        "medications_anon",
        "observations_anon",
        "quarantine_log",
        "cleaning_audit",
    }
    try:
        with _db_connection() as connection:
            available = {
                row[0]
                for row in connection.execute("SELECT table_name FROM duckdb_tables()").fetchall()
            }
            ready = required_tables.issubset(available)
            table_counts = {
                table: connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
                for table in sorted(required_tables.intersection(available))
            }
    except HTTPException:
        return {"status": "degraded", "database_ready": False, "tables": {}}
    return {
        "status": "ok" if ready else "degraded",
        "database_ready": ready,
        "tables": table_counts,
    }


@app.get("/research-question")
def research_question() -> dict[str, int]:
    with _db_connection() as connection:
        count = int(connection.execute(RESEARCH_QUESTION_SQL).fetchone()[0])
    return _count_response(count)


@app.post("/query/count")
def query_count(spec: ClinicalQuerySpec) -> dict[str, int]:
    with _db_connection() as connection:
        result = execute_clinical_query(connection, spec)
    return _count_response(result["count"])


@app.post("/query/ask")
def query_ask(request: AskRequest) -> dict[str, Any]:
    factory = getattr(app.state, "query_graph_factory", create_query_graph)
    if (
        factory is create_query_graph
        and getattr(app.state, "llm", None) is None
        and not get_google_api_key()
    ):
        raise HTTPException(status_code=503, detail="GOOGLE_API_KEY is required for /query/ask")
    with _db_connection() as connection:
        graph = factory(llm=getattr(app.state, "llm", None), connection=connection)
        result = graph.invoke({"prompt": request.prompt, "retries": 0})
    if result.get("error") == PRIVACY_GATE_MESSAGE:
        raise HTTPException(status_code=403, detail=PRIVACY_GATE_MESSAGE)
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    query_result = result.get("result") or {}
    count = query_result.get("count", query_result.get("patient_count"))
    if count is None:
        raise HTTPException(status_code=500, detail="Query graph returned no count")
    response = _count_response(int(count))
    response["retries"] = int(result.get("retries", 0))
    return response


@app.get("/audit/report")
def audit_report() -> dict[str, Any]:
    with _db_connection() as connection:
        report = build_audit_report(connection)
    research = report.get("research_question", {})
    count = research.get("patient_count", research.get("count"))
    if count is not None:
        _enforce_privacy_gate(int(count))
    return report
