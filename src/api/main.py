"""FastAPI endpoints for deterministic counts and validated natural-language queries."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from typing import Any, Iterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

from ..analytics.trajectory import build_trajectory
from ..agent.query_graph import (
    PRIVACY_GATE_MESSAGE,
    create_query_graph,
    execute_clinical_query,
    privacy_gate_error,
    serialize_query_spec,
)
from ..config import get_duckdb_path, get_google_api_key
from ..db import connect_database, get_sql_dialect
from ..pipeline.metrics import build_audit_report, count_research_question
from ..schemas.query_spec import ClinicalQuerySpec

app = FastAPI(title="Dumroo Clinical Platform")
frontend_origins = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_URL", "http://localhost:3010,http://127.0.0.1:3010"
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

DUCKDB_REQUIRED_TABLES = {
    "patients_anon",
    "conditions_anon",
    "medications_anon",
    "observations_anon",
    "quarantine_log",
    "cleaning_audit",
}
SUPABASE_REQUIRED_TABLES = {
    "patients_anon",
    "conditions_anon",
    "medications_anon",
    "observations_anon",
    "cleaning_audit",
    "quarantine_summary",
    "audit_metrics",
}


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1)


def _database_path() -> Path:
    configured = getattr(app.state, "db_path", None)
    return Path(configured) if configured else get_duckdb_path()


@contextmanager
def _db_connection() -> Iterator[Any]:
    try:
        connection = connect_database(duckdb_path=_database_path())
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
    try:
        dialect = get_sql_dialect()
        required_tables = (
            SUPABASE_REQUIRED_TABLES if dialect == "postgresql" else DUCKDB_REQUIRED_TABLES
        )
        with _db_connection() as connection:
            if dialect == "postgresql":
                available = {
                    row[0]
                    for row in connection.execute(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = current_schema()"
                    ).fetchall()
                }
            else:
                available = {
                    row[0]
                    for row in connection.execute(
                        "SELECT table_name FROM duckdb_tables()"
                    ).fetchall()
                }
            ready = required_tables.issubset(available)
            table_counts = {}
            for table in sorted(required_tables.intersection(available)):
                count = int(
                    connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
                )
                table_counts[table] = count if count >= 10 else None
    except Exception:
        return {"status": "degraded", "database_ready": False, "tables": {}}
    return {
        "status": "ok" if ready else "degraded",
        "database_ready": ready,
        "tables": table_counts,
    }


@app.get("/research-question")
def research_question() -> dict[str, int]:
    dialect = get_sql_dialect()
    with _db_connection() as connection:
        count = count_research_question(connection, dialect=dialect)
    return _count_response(count)


@app.get("/analytics/trajectory")
def analytics_trajectory(
    bin_months: int = 3,
    window: str = "12",
    window_months: str | None = None,
) -> dict[str, Any]:
    try:
        dialect = get_sql_dialect()
        with _db_connection() as connection:
            return build_trajectory(
                connection,
                bin_months=bin_months,
                window=window,
                window_months=window_months,
                dialect=dialect,
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/query/count")
def query_count(spec: ClinicalQuerySpec) -> dict[str, int]:
    dialect = get_sql_dialect()
    with _db_connection() as connection:
        result = execute_clinical_query(connection, spec, dialect=dialect)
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
    dialect = get_sql_dialect()
    with _db_connection() as connection:
        graph = factory(
            llm=getattr(app.state, "llm", None),
            connection=connection,
            dialect=dialect,
        )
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
    raw_query_spec = result.get("query_spec") or result.get("spec")
    if raw_query_spec is None:
        raise HTTPException(
            status_code=500, detail="Query graph returned no validated query specification"
        )
    response["query_spec"] = serialize_query_spec(raw_query_spec)
    return response


@app.get("/audit/report")
def audit_report() -> dict[str, Any]:
    dialect = get_sql_dialect()
    with _db_connection() as connection:
        report = build_audit_report(connection, dialect=dialect)
    research = report.get("research_question", {})
    count = research.get("patient_count", research.get("count"))
    if count is not None:
        _enforce_privacy_gate(int(count))
    return report
