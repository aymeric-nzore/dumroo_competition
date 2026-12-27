"""Exact research-question aggregate and PII-free JSON audit report."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb

from ..config import HBA1C_LOINC_CODE, METFORMIN_GENERIC_NAME, SNOMED_DIABETES_CODE
from .ingest import CSV_SCHEMAS, quote_identifier

RESEARCH_QUESTION_SQL = f"""
WITH first_metformin AS (
    SELECT anon_id, min(start_date) AS first_metformin_date
    FROM medications_anon
    WHERE generic_name = '{METFORMIN_GENERIC_NAME}'
    GROUP BY anon_id
),
diabetes_patients AS (
    SELECT DISTINCT anon_id
    FROM conditions_anon
    WHERE code = '{SNOMED_DIABETES_CODE}'
),
qualifying_labs AS (
    SELECT DISTINCT f.anon_id
    FROM first_metformin AS f
    JOIN observations_anon AS o ON o.anon_id = f.anon_id
    WHERE o.code = '{HBA1C_LOINC_CODE}'
      AND o.unit = '%'
      AND o.numeric_value > 5.7
      AND o.observation_date > f.first_metformin_date
),
eligible AS (
    SELECT f.anon_id
    FROM first_metformin AS f
    JOIN patients_anon AS p ON p.anon_id = f.anon_id
    JOIN diabetes_patients AS d ON d.anon_id = f.anon_id
    JOIN qualifying_labs AS q ON q.anon_id = f.anon_id
    WHERE f.first_metformin_date >= p.birthdate + INTERVAL 18 YEARS
)
SELECT count(*) AS patient_count FROM eligible
"""


def _count(connection: duckdb.DuckDBPyConnection, table: str) -> int:
    return connection.execute(f"SELECT count(*) FROM {quote_identifier(table)}").fetchone()[0]


def _grouped_quarantine(
    connection: duckdb.DuckDBPyConnection,
    column: str,
) -> dict[str, int]:
    if column not in {"source_file", "reason", "rule_name"}:
        raise ValueError(f"Unsupported quarantine grouping column: {column}")
    rows = connection.execute(
        f"""
        SELECT {column}, count(*)
        FROM quarantine_log
        GROUP BY {column}
        ORDER BY {column}
        """
    ).fetchall()
    return {str(key): int(value) for key, value in rows}


def _cleaning_audit(connection: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT source_file, rule_name, affected_rows, details_json
        FROM cleaning_audit
        ORDER BY source_file, rule_name
        """
    ).fetchall()
    report: list[dict[str, Any]] = []
    for source_file, rule_name, affected_rows, details_json in rows:
        details: Any = None
        if details_json is not None:
            details = json.loads(details_json) if isinstance(details_json, str) else details_json
        report.append(
            {
                "source_file": source_file,
                "rule_name": rule_name,
                "affected_rows": int(affected_rows),
                "details": details,
            }
        )
    return report


def build_audit_report(connection: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Build an aggregate-only report; raw quarantine rows are never serialized."""

    patient_count = int(connection.execute(RESEARCH_QUESTION_SQL).fetchone()[0])
    table_counts: dict[str, dict[str, int]] = {}
    for table in CSV_SCHEMAS:
        table_counts[table] = {
            "raw_rows": _count(connection, f"raw_{table}"),
            "deduplicated_rows": _count(connection, f"dedup_{table}"),
            "normalized_rows": _count(connection, f"normalized_{table}"),
            "anonymous_rows": _count(connection, f"{table}_anon"),
        }
    return {
        "research_question": {
            "patient_count": patient_count,
            "count": patient_count,
            "criteria": {
                "age_at_first_metformin_minimum_years": 18,
                "diagnosis_snomed_code": SNOMED_DIABETES_CODE,
                "metformin_generic_name": METFORMIN_GENERIC_NAME,
                "hba1c_loinc_code": HBA1C_LOINC_CODE,
                "hba1c_strictly_greater_than_percent": 5.7,
                "hba1c_date_strictly_after_first_metformin": True,
            },
            "sql": RESEARCH_QUESTION_SQL.strip(),
        },
        "table_counts": table_counts,
        "cleaning_audit": _cleaning_audit(connection),
        "quarantine": {
            "total_rows": _count(connection, "quarantine_log"),
            "by_source_file": _grouped_quarantine(connection, "source_file"),
            "by_reason": _grouped_quarantine(connection, "reason"),
            "by_rule": _grouped_quarantine(connection, "rule_name"),
        },
    }


def write_audit_report(report: dict[str, Any], path: str | Path) -> Path:
    output = Path(path).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return output
