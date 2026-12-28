"""LangGraph query generation, validation, auto-repair, and safe execution."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, TypedDict

import duckdb
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph

from ..config import (
    METFORMIN_GENERIC_NAME,
    get_google_api_key,
)
from ..schemas.query_spec import ClinicalQuerySpec

MAX_AUTO_REPAIR_ATTEMPTS = 3
PRIVACY_GATE_MESSAGE = "Suppressed: cohort size < 10"
ENGLISH_OUTPUT_INSTRUCTION = (
    "Respond in English. Use English for any free-text description. "
    "Return only a valid ClinicalQuerySpec JSON object and do not include patient data."
)


class QueryGraphState(TypedDict, total=False):
    prompt: str
    raw_spec: Any
    spec: ClinicalQuerySpec | None
    query_spec: dict[str, Any]
    validation_errors: list[str]
    retries: int
    result: dict[str, Any] | None
    error: str | None


class SpecGenerationError(ValueError):
    def __init__(self, message: str, raw: Any = None) -> None:
        super().__init__(message)
        self.raw = raw


def privacy_gate_error(count: int | None) -> str | None:
    if count is not None and int(count) < 10:
        return PRIVACY_GATE_MESSAGE
    return None


def serialize_query_spec(spec: ClinicalQuerySpec | Any) -> dict[str, Any]:
    """Return only the validated, aggregate-oriented query specification."""

    validated = ClinicalQuerySpec.model_validate(spec)
    return validated.model_dump(mode="json", exclude_none=True)


def _coerce_spec(value: Any) -> ClinicalQuerySpec:
    if isinstance(value, ClinicalQuerySpec):
        return value
    if hasattr(value, "content"):
        value = value.content
    if isinstance(value, str):
        value = json.loads(value)
    if isinstance(value, dict):
        return ClinicalQuerySpec.model_validate(value)
    raise ValueError(f"Unsupported structured output type: {type(value).__name__}")


def _parse_structured_response(response: Any) -> ClinicalQuerySpec:
    raw = response
    try:
        if isinstance(response, dict) and ("parsed" in response or "raw" in response):
            raw = response.get("raw", response)
            parsed = response.get("parsed")
            return _coerce_spec(parsed if parsed is not None else raw)
        return _coerce_spec(response)
    except Exception as exc:
        raise SpecGenerationError(str(exc), raw) from exc


def _call_structured_llm(llm: Any, prompt: str) -> Any:
    structured = llm.with_structured_output(
        ClinicalQuerySpec,
        method="json_schema",
        include_raw=True,
    )
    if hasattr(structured, "invoke"):
        return structured.invoke(prompt)
    return structured


def _default_llm() -> Any:
    api_key = get_google_api_key()
    if not api_key:
        raise RuntimeError("GOOGLE_API_KEY is required for /query/ask")
    return ChatGoogleGenerativeAI(
        model="gemini-3.5-flash-lite",
        api_key=api_key,
        temperature=0,
    )


def build_count_query(
    spec: ClinicalQuerySpec, *, dialect: str = "duckdb"
) -> tuple[str, list[Any]]:
    """Translate a validated spec into a parameterized aggregate query."""

    if dialect not in {"duckdb", "postgresql"}:
        raise ValueError(f"Unsupported SQL dialect: {dialect}")

    ctes: list[str] = []
    parameters: list[Any] = []
    medication = spec.medication
    lab = spec.lab
    needs_first_medication = medication is not None or (
        lab is not None and lab.after_medication_start
    )

    if needs_first_medication:
        generic_name = medication.generic_name if medication else METFORMIN_GENERIC_NAME
        ctes.append(
            """
            first_medication AS (
                SELECT anon_id, min(start_date) AS first_start
                FROM medications_anon
                WHERE generic_name = ?
                GROUP BY anon_id
            )
            """
        )
        parameters.append(generic_name)

    if spec.diagnosis is not None:
        ctes.append(
            """
            diagnosis_patients AS (
                SELECT DISTINCT anon_id
                FROM conditions_anon
                WHERE code = ?
            )
            """
        )
        parameters.append(spec.diagnosis.snomed_code)

    if lab is not None:
        if lab.operator not in {">", ">=", "<", "<=", "="}:
            raise ValueError(f"Unsupported lab operator: {lab.operator}")
        lab_sql = "qualifying_labs AS (SELECT DISTINCT o.anon_id FROM observations_anon o"
        lab_parameters: list[Any] = []
        if needs_first_medication:
            lab_sql += " JOIN first_medication f ON f.anon_id = o.anon_id"
        lab_sql += " WHERE o.code = ? AND o.unit = ? AND o.numeric_value " + lab.operator + " ?"
        lab_parameters.extend((lab.loinc_code, lab.unit, lab.value))
        if needs_first_medication and lab.after_medication_start:
            lab_sql += " AND o.observation_date > f.first_start"
        lab_sql += ")"
        ctes.append(lab_sql)
        parameters.extend(lab_parameters)

    query = "SELECT count(DISTINCT p.anon_id) FROM patients_anon p"
    if medication is not None:
        query += " JOIN first_medication f ON f.anon_id = p.anon_id"
    if spec.diagnosis is not None:
        query += " JOIN diagnosis_patients d ON d.anon_id = p.anon_id"
    if lab is not None:
        query += " JOIN qualifying_labs q ON q.anon_id = p.anon_id"

    if medication is not None and medication.min_age_at_first_start is not None:
        if dialect == "duckdb":
            query += " WHERE f.first_start >= p.birthdate + CAST(? AS INTEGER) * INTERVAL 1 YEAR"
        else:
            query += " WHERE f.first_start >= p.birthdate + make_interval(years => ?)"
        parameters.append(medication.min_age_at_first_start)

    if ctes:
        query = "WITH " + ", ".join(ctes) + " " + query
    if dialect == "postgresql":
        query = query.replace("?", "%s")
    return query, parameters


def execute_clinical_query(
    connection: Any,
    spec: ClinicalQuerySpec,
    *,
    dialect: str = "duckdb",
) -> dict[str, int]:
    query, parameters = build_count_query(spec, dialect=dialect)
    count = int(connection.execute(query, parameters).fetchone()[0])
    return {"count": count, "patient_count": count}


def create_query_graph(
    llm: Any = None,
    *,
    connection: Any = None,
    executor: Callable[[ClinicalQuerySpec], dict[str, Any]] | None = None,
    dialect: str = "duckdb",
):
    """Build a compiled graph; LLM and executor are injectable for tests."""

    def generate_spec(state: QueryGraphState) -> dict[str, Any]:
        try:
            selected_llm = llm if llm is not None else _default_llm()
            response = _call_structured_llm(
                selected_llm,
                f"{ENGLISH_OUTPUT_INSTRUCTION}\nOriginal request: {state['prompt']}",
            )
            spec = _parse_structured_response(response)
            return {
                "spec": spec,
                "raw_spec": response,
                "validation_errors": [],
                "error": None,
            }
        except Exception as exc:
            return {
                "spec": None,
                "raw_spec": getattr(exc, "raw", None),
                "validation_errors": [str(exc)],
                "error": None,
            }

    def validate_spec(state: QueryGraphState) -> dict[str, Any]:
        errors = list(state.get("validation_errors") or [])
        spec = state.get("spec")
        if spec is not None:
            try:
                spec = ClinicalQuerySpec.model_validate(spec)
                errors = []
            except Exception as exc:
                errors = [str(exc)]
        elif not errors:
            errors = ["No clinical query specification was generated"]
        result: dict[str, Any] = {"spec": spec, "validation_errors": errors}
        if errors and state.get("retries", 0) >= MAX_AUTO_REPAIR_ATTEMPTS:
            result["error"] = "Auto-repair failed after 3 attempts"
        return result

    def route_after_validation(state: QueryGraphState) -> str:
        if state.get("spec") is not None and not state.get("validation_errors"):
            return "execute_sql"
        if state.get("retries", 0) < MAX_AUTO_REPAIR_ATTEMPTS:
            return "auto_repair"
        return "failed"

    def auto_repair(state: QueryGraphState) -> dict[str, Any]:
        retries = state.get("retries", 0) + 1
        repair_prompt = f"""
{ENGLISH_OUTPUT_INSTRUCTION}
Repair the following invalid clinical query JSON. Return only a valid
ClinicalQuerySpec with intent=count_patients and no individual projections.
Original request: {state['prompt']}
Validation errors: {state.get('validation_errors', [])}
Invalid payload: {str(state.get('raw_spec'))[:4000]}
Repair attempt: {retries}/{MAX_AUTO_REPAIR_ATTEMPTS}
"""
        try:
            selected_llm = llm if llm is not None else _default_llm()
            response = _call_structured_llm(selected_llm, repair_prompt)
            spec = _parse_structured_response(response)
            return {
                "spec": spec,
                "raw_spec": response,
                "retries": retries,
                "validation_errors": [],
                "error": None,
            }
        except Exception as exc:
            return {
                "spec": None,
                "raw_spec": getattr(exc, "raw", None),
                "retries": retries,
                "validation_errors": [str(exc)],
                "error": None,
            }

    def execute_sql(state: QueryGraphState) -> dict[str, Any]:
        spec = state["spec"]
        if executor is not None:
            result = executor(spec)
        elif connection is not None:
            result = execute_clinical_query(connection, spec, dialect=dialect)
        else:
            raise RuntimeError("A DuckDB connection or query executor is required")
        if isinstance(result, int):
            result = {"count": result, "patient_count": result}
        return {
            "result": result,
            "query_spec": serialize_query_spec(spec),
            "error": None,
        }

    def privacy_gate(state: QueryGraphState) -> dict[str, Any]:
        result = state.get("result") or {}
        count = result.get("count", result.get("patient_count"))
        error = privacy_gate_error(count)
        if error:
            return {"result": None, "error": error}
        return {"error": None}

    def failed(state: QueryGraphState) -> dict[str, Any]:
        return {"error": state.get("error") or "Invalid clinical query specification"}

    builder = StateGraph(QueryGraphState)
    builder.add_node("generate_spec", generate_spec)
    builder.add_node("validate_spec", validate_spec)
    builder.add_node("auto_repair", auto_repair)
    builder.add_node("execute_sql", execute_sql)
    builder.add_node("privacy_gate", privacy_gate)
    builder.add_node("failed", failed)
    builder.add_edge(START, "generate_spec")
    builder.add_edge("generate_spec", "validate_spec")
    builder.add_conditional_edges(
        "validate_spec",
        route_after_validation,
        {"execute_sql": "execute_sql", "auto_repair": "auto_repair", "failed": "failed"},
    )
    builder.add_edge("auto_repair", "validate_spec")
    builder.add_edge("execute_sql", "privacy_gate")
    builder.add_edge("privacy_gate", END)
    builder.add_edge("failed", END)
    return builder.compile()


build_query_graph = create_query_graph
