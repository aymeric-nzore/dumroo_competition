from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from src.agent.query_graph import create_query_graph
from src.schemas.query_spec import ClinicalQuerySpec


def _condition(patient: str, start: str = "2010-01-01") -> list[str]:
    return [start, "", patient, "encounter", "44054006", "Diabetes"]


def _metformin(patient: str, start: str) -> list[str]:
    return [start, "", patient, "", "encounter", "rxnorm", "Metformin 500 MG", "", "", "", "", "", ""]


def _hba1c(patient: str, date: str, value: str, unit: str = "%") -> list[str]:
    return [date, patient, "encounter", "4548-4", "HbA1c", value, unit, "Numeric"]


def test_research_question_age_threshold_and_strict_temporality(
    dataset_factory,
    pipeline_runner,
    patient_row,
):
    data_dir = dataset_factory(
        patients=[
            patient_row("adult_exact", "2000-01-01"),
            patient_row("underage", "2000-01-02"),
            patient_row("same_day_only", "1980-01-01"),
            patient_row("threshold_only", "1980-01-01"),
        ],
        conditions=[
            _condition("adult_exact"),
            _condition("underage"),
            _condition("same_day_only"),
            _condition("threshold_only"),
        ],
        medications=[
            _metformin("adult_exact", "2018-01-01"),
            _metformin("adult_exact", "2020-01-01"),
            _metformin("underage", "2018-01-01"),
            _metformin("same_day_only", "2020-01-01"),
            _metformin("threshold_only", "2020-01-01"),
        ],
        observations=[
            _hba1c("adult_exact", "2018-01-01", "9.0"),
            _hba1c("adult_exact", "2018-01-02", "5.7"),
            _hba1c("adult_exact", "2018-01-03", "5.8"),
            _hba1c("underage", "2018-01-02", "9.0"),
            _hba1c("same_day_only", "2020-01-01", "9.0"),
            _hba1c("threshold_only", "2020-01-02", "5.7"),
        ],
    )

    report, _ = pipeline_runner(data_dir)

    # adult_exact is exactly 18 on the first start date. The later metformin
    # prescription, same-day lab, and threshold-equal lab must not change it.
    assert report["research_question"]["patient_count"] == 1


VALID_PAYLOAD = {
    "intent": "count_patients",
    "diagnosis": {"snomed_code": "44054006"},
    "medication": {"generic_name": "metformin", "min_age_at_first_start": 18},
    "lab": {"loinc_code": "4548-4", "operator": ">", "value": 5.7, "unit": "%"},
}


class _FakeRunnable:
    def __init__(self, llm: "_FakeLLM") -> None:
        self.llm = llm

    def invoke(self, prompt: str):
        self.llm.calls += 1
        if self.llm.calls <= self.llm.invalid_attempts:
            return {"raw": "{this-is-not-valid-json", "parsed": None}
        return {
            "raw": json.dumps(VALID_PAYLOAD),
            "parsed": ClinicalQuerySpec.model_validate(VALID_PAYLOAD),
        }


class _FakeLLM:
    def __init__(self, invalid_attempts: int) -> None:
        self.invalid_attempts = invalid_attempts
        self.calls = 0

    def with_structured_output(self, schema, *, method, include_raw):
        assert schema is ClinicalQuerySpec
        assert method == "json_schema"
        assert include_raw is True
        return _FakeRunnable(self)


def test_langgraph_auto_repair_with_mocked_invalid_json():
    llm = _FakeLLM(invalid_attempts=1)
    graph = create_query_graph(llm, executor=lambda spec: {"count": 12, "patient_count": 12})

    result = graph.invoke({"prompt": "Count the eligible patients", "retries": 0})

    assert result["error"] is None
    assert result["result"]["count"] == 12
    assert result["retries"] == 1
    assert llm.calls == 2


def test_langgraph_auto_repair_stops_after_three_attempts():
    llm = _FakeLLM(invalid_attempts=10)
    graph = create_query_graph(llm, executor=lambda spec: {"count": 12})

    result = graph.invoke({"prompt": "Count patients", "retries": 0})

    assert result["error"] == "Auto-repair failed after 3 attempts"
    assert result["retries"] == 3
    assert llm.calls == 4


def test_query_spec_rejects_individual_projections():
    with pytest.raises(ValidationError):
        ClinicalQuerySpec.model_validate({"intent": "count_patients", "projection": "ssn"})
