from __future__ import annotations

import math

import duckdb
from fastapi.testclient import TestClient

from src.api.main import app


def _condition(patient: str, start: str = "2010-01-01") -> list[str]:
    return [start, "", patient, "encounter", "44054006", "Diabetes"]


def _metformin(patient: str, start: str = "2020-01-01") -> list[str]:
    return [start, "", patient, "", "encounter", "rxnorm", "Metformin 500 MG", "", "", "", "", "", ""]


def _hba1c(patient: str, date: str, value: str = "6.0", unit: str = "%") -> list[str]:
    return [date, patient, "encounter", "4548-4", "HbA1c", value, unit, "Numeric"]


def test_hba1c_ifcc_conversion_then_unknown_unit_quarantine(
    dataset_factory, pipeline_runner, patient_row
):
    data_dir = dataset_factory(
        patients=[patient_row("p1", "1980-01-01")],
        conditions=[_condition("p1")],
        medications=[_metformin("p1")],
        observations=[
            _hba1c("p1", "2020-01-02", "39", "mmol/mol"),
            _hba1c("p1", "2020-01-03", "6.0", "unknown-unit"),
            _hba1c("p1", "2020-01-04", "not-a-number", "%"),
        ],
    )

    report, database = pipeline_runner(data_dir)

    assert report["research_question"]["patient_count"] == 1
    assert report["quarantine"]["by_reason"]["invalid_hba1c_unit"] == 1
    assert report["quarantine"]["by_reason"]["invalid_hba1c_value"] == 1
    connection = duckdb.connect(str(database), read_only=True)
    try:
        value, unit = connection.execute(
            "SELECT numeric_value, unit FROM observations_anon WHERE code = '4548-4'"
        ).fetchone()
    finally:
        connection.close()
    assert unit == "%"
    assert math.isclose(value, 0.09148 * 39 + 2.152)


def test_impossible_and_pre_natal_dates_are_quarantined(
    dataset_factory, pipeline_runner, patient_row
):
    data_dir = dataset_factory(
        patients=[patient_row("p1", "2000-01-01")],
        conditions=[_condition("p1")],
        medications=[_metformin("p1", "1999-01-01"), _metformin("p1", "2020-01-01")],
        observations=[
            _hba1c("p1", "2029-02-30"),
            _hba1c("p1", "1999-12-31"),
            _hba1c("p1", "2020-01-02"),
        ],
    )

    report, _ = pipeline_runner(data_dir)

    assert report["quarantine"]["by_reason"]["invalid_event_date"] == 1
    assert report["quarantine"]["by_reason"]["event_before_birth"] == 2
    assert report["table_counts"]["medications"]["normalized_rows"] == 1
    assert report["table_counts"]["observations"]["normalized_rows"] == 1


def test_orphan_patient_records_are_quarantined(
    dataset_factory, pipeline_runner, patient_row
):
    data_dir = dataset_factory(
        patients=[patient_row("known", "1980-01-01")],
        conditions=[_condition("orphan")],
        medications=[_metformin("orphan")],
        observations=[_hba1c("orphan", "2020-01-02")],
    )

    report, _ = pipeline_runner(data_dir)

    assert report["quarantine"]["by_reason"]["orphan_patient"] == 3
    assert report["table_counts"]["conditions"]["normalized_rows"] == 0
    assert report["table_counts"]["medications"]["normalized_rows"] == 0
    assert report["table_counts"]["observations"]["normalized_rows"] == 0


def _full_query_spec() -> dict:
    return {
        "intent": "count_patients",
        "diagnosis": {"snomed_code": "44054006"},
        "medication": {"generic_name": "metformin", "min_age_at_first_start": 18},
        "lab": {"loinc_code": "4548-4", "operator": ">", "value": 5.7, "unit": "%"},
    }


def _eligible_rows(patient_row, count: int) -> dict[str, list[list[str]]]:
    patients = []
    conditions = []
    medications = []
    observations = []
    for index in range(count):
        patient = f"patient_{index}"
        patients.append(patient_row(patient, "1980-01-01"))
        conditions.append(_condition(patient))
        medications.append(_metformin(patient))
        observations.append(_hba1c(patient, "2020-01-02", "6.0"))
    return {
        "patients": patients,
        "conditions": conditions,
        "medications": medications,
        "observations": observations,
    }


def test_privacy_gate_blocks_any_count_under_ten(
    dataset_factory, pipeline_runner, patient_row, monkeypatch
):
    data_dir = dataset_factory(**_eligible_rows(patient_row, 1))
    _, database = pipeline_runner(data_dir)
    monkeypatch.setattr(app.state, "db_path", str(database), raising=False)

    with TestClient(app) as client:
        response = client.post("/query/count", json=_full_query_spec())
        assert response.status_code == 403
        assert response.json()["detail"] == "Suppressed: cohort size < 10"
        assert client.get("/research-question").status_code == 403

        no_match = _full_query_spec()
        no_match["diagnosis"]["snomed_code"] = "0"
        assert client.post("/query/count", json=no_match).status_code == 403


def test_api_endpoints_with_cohort_of_ten(
    dataset_factory, pipeline_runner, patient_row, monkeypatch
):
    data_dir = dataset_factory(**_eligible_rows(patient_row, 10))
    _, database = pipeline_runner(data_dir)
    monkeypatch.setattr(app.state, "db_path", str(database), raising=False)

    class FakeGraph:
        def invoke(self, state):
            return {
                "result": {"count": 10, "patient_count": 10},
                "spec": _full_query_spec(),
                "error": None,
                "retries": 0,
            }

    monkeypatch.setattr(
        app.state,
        "query_graph_factory",
        lambda **kwargs: FakeGraph(),
        raising=False,
    )

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["database_ready"] is True

        research = client.get("/research-question")
        assert research.status_code == 200
        assert research.json()["count"] == 10

        count = client.post("/query/count", json=_full_query_spec())
        assert count.status_code == 200
        assert count.json()["count"] == 10

        ask = client.post("/query/ask", json={"prompt": "Count eligible patients"})
        assert ask.status_code == 200
        assert ask.json()["count"] == 10
        assert ask.json()["retries"] == 0
        assert ask.json()["query_spec"]["diagnosis"]["snomed_code"] == "44054006"
        assert "raw_spec" not in ask.json()

        audit = client.get("/audit/report")
        assert audit.status_code == 200
        assert audit.json()["research_question"]["patient_count"] == 10


def test_health_suppresses_table_counts_below_ten(
    dataset_factory, pipeline_runner, patient_row, monkeypatch
):
    data_dir = dataset_factory(**_eligible_rows(patient_row, 1))
    _, database = pipeline_runner(data_dir)
    monkeypatch.setattr(app.state, "db_path", str(database), raising=False)

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    tables = response.json()["tables"]
    assert tables["patients_anon"] is None
    assert tables["quarantine_log"] is None
