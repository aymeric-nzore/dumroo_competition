from __future__ import annotations

import pytest

from src.agent.query_graph import build_count_query
from src.db import get_data_backend, get_sql_dialect
from src.pipeline.metrics import build_audit_report
from src.schemas.query_spec import ClinicalQuerySpec


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else (0,)

    def fetchall(self):
        return self.rows


class _SupabaseConnection:
    def __init__(self):
        self.queries = []
        self.counts = {
            "patients_anon": 10,
            "conditions_anon": 20,
            "medications_anon": 30,
            "observations_anon": 40,
        }

    def execute(self, query, parameters=None):
        self.queries.append(query)
        normalized = " ".join(query.split())
        if "WITH first_metformin" in normalized:
            return _Result([(66,)])
        if "FROM quarantine_summary" in normalized:
            return _Result(
                [
                    ("patients.csv", "invalid_date", "invalid_event_date", 2),
                    ("observations.csv", "invalid_date", "invalid_event_date", 3),
                ]
            )
        if "FROM cleaning_audit" in normalized:
            return _Result([("patients.csv", "dates", 2, '{"source":"test"}')])
        for table, count in self.counts.items():
            if f'FROM "{table}"' in normalized:
                return _Result([(count,)])
        raise AssertionError(f"Unexpected query: {query}")


def _spec() -> ClinicalQuerySpec:
    return ClinicalQuerySpec.model_validate(
        {
            "intent": "count_patients",
            "diagnosis": {"snomed_code": "44054006"},
            "medication": {"generic_name": "metformin", "min_age_at_first_start": 18},
            "lab": {
                "loinc_code": "4548-4",
                "operator": ">",
                "value": 5.7,
                "unit": "%",
            },
        }
    )


def test_postgresql_query_uses_psycopg_parameters_and_age_syntax():
    query, parameters = build_count_query(_spec(), dialect="postgresql")

    assert "?" not in query
    assert "%s" in query
    assert "make_interval(years => %s)" in query
    assert parameters == ["metformin", "44054006", "4548-4", "%", 5.7, 18]


def test_supabase_audit_uses_only_anonymous_and_aggregate_tables():
    connection = _SupabaseConnection()

    report = build_audit_report(connection, dialect="postgresql")

    assert report["research_question"]["patient_count"] == 66
    assert report["table_counts"]["patients"] == {"anonymous_rows": 10}
    assert report["quarantine"]["total_rows"] == 5
    assert report["quarantine"]["by_reason"] == {"invalid_date": 5}
    assert report["cleaning_audit"][0]["details"] == {"source": "test"}
    assert not any(
        "quarantine_log" in query or "raw_" in query or "dedup_" in query
        for query in connection.queries
    )


def test_backend_selection_preserves_duckdb_default(monkeypatch):
    monkeypatch.delenv("DATA_BACKEND", raising=False)
    assert get_data_backend() == "duckdb"
    assert get_sql_dialect() == "duckdb"

    monkeypatch.setenv("DATA_BACKEND", "supabase")
    assert get_data_backend() == "postgresql"
    assert get_sql_dialect() == "postgresql"

    monkeypatch.setenv("DATA_BACKEND", "invalid")
    with pytest.raises(ValueError):
        get_data_backend()
