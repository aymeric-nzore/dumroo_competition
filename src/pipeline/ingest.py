"""CSV ingestion with explicit, row-level quarantine accounting."""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import duckdb


@dataclass(frozen=True)
class CsvSchema:
    file_name: str
    columns: tuple[str, ...]


CSV_SCHEMAS: dict[str, CsvSchema] = {
    "patients": CsvSchema(
        "patients.csv",
        (
            "Id",
            "BIRTHDATE",
            "DEATHDATE",
            "SSN",
            "DRIVERS",
            "PASSPORT",
            "PREFIX",
            "FIRST",
            "LAST",
            "SUFFIX",
            "MAIDEN",
            "MARITAL",
            "RACE",
            "ETHNICITY",
            "GENDER",
            "BIRTHPLACE",
            "ADDRESS",
            "CITY",
            "STATE",
            "COUNTY",
            "ZIP",
            "LAT",
            "LON",
            "HEALTHCARE_EXPENSES",
            "HEALTHCARE_COVERAGE",
        ),
    ),
    "conditions": CsvSchema(
        "conditions.csv",
        ("START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"),
    ),
    "medications": CsvSchema(
        "medications.csv",
        (
            "START",
            "STOP",
            "PATIENT",
            "PAYER",
            "ENCOUNTER",
            "CODE",
            "DESCRIPTION",
            "BASE_COST",
            "PAYER_COVERAGE",
            "DISPENSES",
            "TOTALCOST",
            "REASONCODE",
            "REASONDESCRIPTION",
        ),
    ),
    "observations": CsvSchema(
        "observations.csv",
        ("DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"),
    ),
}


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _table_names() -> list[str]:
    names = ["quarantine_log", "cleaning_audit", "patient_identity_map"]
    for table in CSV_SCHEMAS:
        names.extend(
            (
                f"raw_{table}",
                f"dedup_{table}",
                f"normalized_{table}",
                f"{table}_anon",
            )
        )
    return names


def reset_pipeline_tables(connection: duckdb.DuckDBPyConnection) -> None:
    """Drop only tables owned by this pipeline, never unrelated tables."""

    for table in reversed(_table_names()):
        connection.execute(f"DROP TABLE IF EXISTS {quote_identifier(table)}")


def create_audit_tables(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(
        """
        CREATE TABLE quarantine_log (
            quarantine_id VARCHAR PRIMARY KEY,
            source_file VARCHAR NOT NULL,
            raw_row_json JSON NOT NULL,
            reason VARCHAR NOT NULL,
            rule_name VARCHAR NOT NULL,
            ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE cleaning_audit (
            source_file VARCHAR NOT NULL,
            rule_name VARCHAR NOT NULL,
            affected_rows BIGINT NOT NULL,
            details_json JSON
        )
        """
    )


def record_audit(
    connection: duckdb.DuckDBPyConnection,
    source_file: str,
    rule_name: str,
    affected_rows: int,
    details: dict[str, Any] | None = None,
) -> None:
    details_json = json.dumps(details, ensure_ascii=False, sort_keys=True) if details is not None else None
    connection.execute(
        """
        INSERT INTO cleaning_audit (source_file, rule_name, affected_rows, details_json)
        VALUES (?, ?, ?, ?)
        """,
        [source_file, rule_name, int(affected_rows), details_json],
    )


def _quarantine_id(source_file: str, row_number: int, reason: str, rule_name: str, raw_json: str) -> str:
    payload = f"{source_file}:{row_number}:{reason}:{rule_name}:{raw_json}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def insert_quarantine_rows(
    connection: duckdb.DuckDBPyConnection,
    rows: Iterable[tuple[str, int, str, str, str]],
    batch_size: int = 50000,
) -> None:
    """Insert quarantine rows using deterministic IDs and batched writes."""

    batch: list[tuple[str, str, str, str, str]] = []
    for source_file, row_number, raw_json, reason, rule_name in rows:
        quarantine_id = _quarantine_id(source_file, row_number, reason, rule_name, raw_json)
        batch.append((quarantine_id, source_file, raw_json, reason, rule_name))
        if len(batch) >= batch_size:
            _flush_quarantine_batch(connection, batch)
    if batch:
        _flush_quarantine_batch(connection, batch)


def _flush_quarantine_batch(
    connection: duckdb.DuckDBPyConnection,
    batch: list[tuple[str, str, str, str, str]],
) -> None:
    connection.executemany(
        """
        INSERT INTO quarantine_log
            (quarantine_id, source_file, raw_row_json, reason, rule_name)
        VALUES (?, ?, ?, ?, ?)
        """,
        batch,
    )
    batch.clear()


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _validate_csv_header(path: Path, schema: CsvSchema) -> None:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        try:
            header = next(csv.reader(handle))
        except StopIteration as exc:
            raise ValueError(f"Empty CSV file: {path}") from exc
    if tuple(header) != schema.columns:
        missing = [column for column in schema.columns if column not in header]
        extra = [column for column in header if column not in schema.columns]
        raise ValueError(
            f"Unexpected header in {path}; missing={missing}, extra={extra}, "
            f"expected_order={list(schema.columns)}"
        )


def _load_csv(
    connection: duckdb.DuckDBPyConnection,
    table: str,
    schema: CsvSchema,
    path: Path,
) -> dict[str, int]:
    _validate_csv_header(path, schema)
    rejects_table = f"rejects_{table}"
    rejects_scan = f"rejects_scan_{table}"
    connection.execute(f"DROP TABLE IF EXISTS {rejects_table}")
    connection.execute(f"DROP TABLE IF EXISTS {rejects_scan}")

    column_definitions = "{" + ", ".join(
        f"{_sql_literal(column)}: 'VARCHAR'" for column in schema.columns
    ) + "}"
    selected_columns = ", ".join(quote_identifier(column) for column in schema.columns)
    json_pairs = ", ".join(
        f"{_sql_literal(column)}, {quote_identifier(column)}" for column in schema.columns
    )
    connection.execute(
        f"""
        CREATE TABLE raw_{table} AS
        SELECT
            {selected_columns},
            row_number() OVER () AS _source_row_number,
            json_object({json_pairs}) AS _raw_row_json
        FROM read_csv(
            {_sql_literal(path.as_posix())},
            header=true,
            columns={column_definitions},
            ignore_errors=true,
            store_rejects=true,
            rejects_table={_sql_literal(rejects_table)},
            rejects_scan={_sql_literal(rejects_scan)},
            parallel=false,
            nullstr='__DUMROO_NULL_SENTINEL__'
        )
        """
    )

    reject_rows = connection.execute(
        f"""
        SELECT line, error_type, csv_line, error_message
        FROM {rejects_table}
        QUALIFY row_number() OVER (
            PARTITION BY line, csv_line
            ORDER BY column_idx, error_type
        ) = 1
        ORDER BY line, column_idx, error_type
        """
    ).fetchall()
    quarantine_rows: list[tuple[str, int, str, str, str]] = []
    for reject_number, (line, error_type, csv_line, error_message) in enumerate(reject_rows, start=1):
        raw_json = json.dumps(
            {
                "line": line,
                "csv_line": csv_line,
                "error_type": error_type,
                "error_message": error_message,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        reason = (
            "invalid_column_count"
            if error_type in {"MISSING COLUMNS", "TOO MANY COLUMNS"}
            else "invalid_csv_row"
        )
        quarantine_rows.append((schema.file_name, reject_number, raw_json, reason, "invalid_csv_row"))
    insert_quarantine_rows(connection, quarantine_rows)

    rows_loaded = connection.execute(f"SELECT count(*) FROM raw_{table}").fetchone()[0]
    counts = {
        "rows_read": rows_loaded + len(reject_rows),
        "rows_loaded": rows_loaded,
        "rows_quarantined": len(reject_rows),
    }
    connection.execute(f"DROP TABLE {rejects_table}")
    connection.execute(f"DROP TABLE {rejects_scan}")
    return counts


def ingest_csv_files(
    connection: duckdb.DuckDBPyConnection,
    data_dir: str | Path,
) -> dict[str, dict[str, int]]:
    """Load all four CSVs and quarantine malformed rows without skipping them."""

    data_path = Path(data_dir).expanduser().resolve()
    all_counts: dict[str, dict[str, int]] = {}
    connection.execute("BEGIN TRANSACTION")
    try:
        reset_pipeline_tables(connection)
        create_audit_tables(connection)
        for table, schema in CSV_SCHEMAS.items():
            path = data_path / schema.file_name
            if not path.is_file():
                raise FileNotFoundError(f"Required CSV not found: {path}")
            counts = _load_csv(connection, table, schema, path)
            all_counts[table] = counts
            record_audit(connection, schema.file_name, "ingestion_rows_read", counts["rows_read"])
            record_audit(connection, schema.file_name, "ingestion_rows_loaded", counts["rows_loaded"])
            record_audit(
                connection,
                schema.file_name,
                "invalid_csv_row",
                counts["rows_quarantined"],
                {"rows_quarantined": counts["rows_quarantined"]},
            )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return all_counts
