"""Batch synchronization from anonymous DuckDB tables to Supabase PostgreSQL.

The raw quarantine_log is deliberately never selected. Only aggregate quarantine
metrics are sent, and dry-run puts PostgreSQL in a read-only session.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime
from typing import Any, Iterator, Sequence

import duckdb
import psycopg

from ..config import PII_COLUMNS, get_database_url, get_duckdb_path
from .metrics import build_audit_report

ANON_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "patients_anon": ("anon_id", "birthdate", "deathdate", "gender"),
    "conditions_anon": ("anon_id", "start_date", "stop_date", "code", "description"),
    "medications_anon": (
        "anon_id",
        "start_date",
        "stop_date",
        "code",
        "description",
        "generic_name",
    ),
    "observations_anon": (
        "anon_id",
        "observation_date",
        "code",
        "description",
        "numeric_value",
        "unit",
    ),
}

AUDIT_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "cleaning_audit": ("source_file", "rule_name", "affected_rows", "details_json"),
    "quarantine_summary": ("source_file", "reason", "rule_name", "row_count"),
}
SYNC_TABLE_COLUMNS = {**ANON_TABLE_COLUMNS, **AUDIT_TABLE_COLUMNS}
TARGET_COLUMNS = {
    table: ("row_hash", *columns) for table, columns in SYNC_TABLE_COLUMNS.items()
}
TARGET_COLUMNS["audit_metrics"] = ("row_hash", "metric_name", "payload_json")
JSON_COLUMNS = {"details_json", "payload_json"}

COLUMN_TYPES = {
    "row_hash": "CHAR(64)",
    "anon_id": "VARCHAR",
    "birthdate": "DATE",
    "deathdate": "DATE",
    "gender": "VARCHAR",
    "start_date": "DATE",
    "stop_date": "DATE",
    "observation_date": "DATE",
    "code": "VARCHAR",
    "description": "TEXT",
    "generic_name": "VARCHAR",
    "numeric_value": "DOUBLE PRECISION",
    "unit": "VARCHAR",
    "source_file": "VARCHAR",
    "rule_name": "VARCHAR",
    "affected_rows": "BIGINT",
    "details_json": "JSONB",
    "reason": "VARCHAR",
    "row_count": "BIGINT",
    "metric_name": "VARCHAR",
    "payload_json": "JSONB",
}

FORBIDDEN_COLUMNS = {column.lower() for column in PII_COLUMNS} | {
    "id",
    "patient_id",
    "ssn",
    "drivers",
    "passport",
    "first",
    "last",
    "address",
}


def _quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _source_query(table: str) -> str:
    if table in ANON_TABLE_COLUMNS:
        columns = ", ".join(_quote_identifier(column) for column in ANON_TABLE_COLUMNS[table])
        return f"SELECT {columns} FROM {_quote_identifier(table)}"
    if table == "cleaning_audit":
        return """
            SELECT source_file, rule_name, affected_rows, details_json
            FROM cleaning_audit
        """
    if table == "quarantine_summary":
        return """
            SELECT source_file, reason, rule_name, count(*) AS row_count
            FROM quarantine_log
            GROUP BY source_file, reason, rule_name
        """
    raise ValueError(f"Table is not allowed for synchronization: {table}")


def _insert_sql(table: str) -> str:
    if table not in TARGET_COLUMNS:
        raise ValueError(f"Target table is not allowed: {table}")
    columns = TARGET_COLUMNS[table]
    column_sql = ", ".join(_quote_identifier(column) for column in columns)
    placeholders = ", ".join(
        "%s::jsonb" if column in JSON_COLUMNS else "%s" for column in columns
    )
    return (
        f"INSERT INTO {_quote_identifier(table)} ({column_sql}) "
        f"VALUES ({placeholders}) ON CONFLICT (row_hash) DO NOTHING"
    )


def _create_target_schema(connection: psycopg.Connection) -> None:
    with connection.cursor() as cursor:
        for table, columns in TARGET_COLUMNS.items():
            definitions = []
            for index, column in enumerate(columns):
                constraint = " PRIMARY KEY" if index == 0 else ""
                definitions.append(
                    f"{_quote_identifier(column)} {COLUMN_TYPES[column]}{constraint}"
                )
            cursor.execute(
                f"CREATE TABLE IF NOT EXISTS {_quote_identifier(table)} "
                f"({', '.join(definitions)})"
            )


def _row_hash(table: str, row: Sequence[Any]) -> str:
    def normalize(value: Any) -> Any:
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        return value

    payload = json.dumps(
        [table, *[normalize(value) for value in row]],
        ensure_ascii=False,
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _batches(cursor: Any, batch_size: int) -> Iterator[Sequence[Any]]:
    while True:
        rows = cursor.fetchmany(batch_size)
        if not rows:
            return
        yield rows


def _insert_batches_copy(
    target_cursor: Any,
    table: str,
    source_cursor: Any,
    batch_size: int,
    *,
    hash_table: str | None = None,
) -> int:
    columns = TARGET_COLUMNS[table]
    column_sql = ", ".join(_quote_identifier(column) for column in columns)
    stage_table = "sync_stage"
    target_cursor.execute(f"DROP TABLE IF EXISTS {_quote_identifier(stage_table)}")
    target_cursor.execute(
        f"CREATE TEMP TABLE {_quote_identifier(stage_table)} "
        f"(LIKE {_quote_identifier(table)} INCLUDING DEFAULTS)"
    )

    rows_sent = 0
    with target_cursor.copy(
        f"COPY {_quote_identifier(stage_table)} ({column_sql}) FROM STDIN"
    ) as copy:
        for rows in _batches(source_cursor, batch_size):
            for row in rows:
                copy.write_row((_row_hash(table, row), *row))
            rows_sent += len(rows)

    if hash_table is not None:
        target_cursor.execute(
            f"INSERT INTO {_quote_identifier(hash_table)} (row_hash) "
            f"SELECT row_hash FROM {_quote_identifier(stage_table)} "
            "ON CONFLICT (row_hash) DO NOTHING"
        )
    target_cursor.execute(
        f"INSERT INTO {_quote_identifier(table)} ({column_sql}) "
        f"SELECT {column_sql} FROM {_quote_identifier(stage_table)} "
        "ON CONFLICT (row_hash) DO NOTHING"
    )
    target_cursor.execute(f"DROP TABLE {_quote_identifier(stage_table)}")

    if hash_table is not None:
        target_cursor.execute(
            f"DELETE FROM {_quote_identifier(table)} AS target "
            "WHERE NOT EXISTS (SELECT 1 FROM "
            f"{_quote_identifier(hash_table)} AS source_hashes "
            "WHERE source_hashes.row_hash = target.row_hash)"
        )
    return rows_sent


def _insert_batches(
    target_cursor: Any,
    table: str,
    source_cursor: Any,
    batch_size: int,
    *,
    hash_table: str | None = None,
) -> int:
    if hasattr(target_cursor, "copy"):
        return _insert_batches_copy(
            target_cursor, table, source_cursor, batch_size, hash_table=hash_table
        )

    rows_sent = 0
    for rows in _batches(source_cursor, batch_size):
        hashed_rows = [(_row_hash(table, row), *row) for row in rows]
        target_cursor.executemany(_insert_sql(table), hashed_rows)
        if hash_table is not None:
            target_cursor.executemany(
                f"INSERT INTO {_quote_identifier(hash_table)} (row_hash) VALUES (%s) "
                "ON CONFLICT (row_hash) DO NOTHING",
                [(row[0],) for row in hashed_rows],
            )
        rows_sent += len(hashed_rows)
    if hash_table is not None:
        target_cursor.execute(
            f"DELETE FROM {_quote_identifier(table)} AS target "
            "WHERE NOT EXISTS (SELECT 1 FROM "
            f"{_quote_identifier(hash_table)} AS source_hashes "
            "WHERE source_hashes.row_hash = target.row_hash)"
        )
    return rows_sent


def _source_schema_and_volumes(
    connection: duckdb.DuckDBPyConnection,
) -> tuple[dict[str, Any], dict[str, int]]:
    schema_report: dict[str, Any] = {}
    volumes: dict[str, int] = {}
    for table, expected in ANON_TABLE_COLUMNS.items():
        actual = [row[0] for row in connection.execute(f"DESCRIBE {table}").fetchall()]
        missing = [column for column in expected if column not in actual]
        forbidden = sorted(FORBIDDEN_COLUMNS.intersection(column.lower() for column in actual))
        if missing or forbidden:
            raise ValueError(f"Unsafe or incomplete source table {table}: missing={missing}, forbidden={forbidden}")
        schema_report[table] = {"columns": actual, "valid": True}
        volumes[table] = int(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0])

    for table in AUDIT_TABLE_COLUMNS:
        if table == "cleaning_audit":
            volumes[table] = int(connection.execute("SELECT count(*) FROM cleaning_audit").fetchone()[0])
        else:
            volumes[table] = int(
                connection.execute(
                    """
                    SELECT count(*) FROM (
                        SELECT source_file, reason, rule_name
                        FROM quarantine_log
                        GROUP BY source_file, reason, rule_name
                    ) AS aggregated_quarantine
                    """
                ).fetchone()[0]
            )
        schema_report[table] = {"valid": True, "raw_rows_exposed": False}
    schema_report["audit_metrics"] = {"valid": True, "payload": "PII-free aggregate JSON"}
    return schema_report, volumes


def _target_schema_report(cursor: Any) -> dict[str, str]:
    report: dict[str, str] = {}
    for table, expected in TARGET_COLUMNS.items():
        cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = %s
            """,
            (table,),
        )
        actual = {row[0] for row in cursor.fetchall()}
        missing = set(expected).difference(actual)
        forbidden = FORBIDDEN_COLUMNS.intersection(column.lower() for column in actual)
        if forbidden:
            report[table] = "unsafe"
        elif not actual:
            report[table] = "missing"
        elif missing:
            report[table] = "incomplete"
        else:
            report[table] = "present"
    return report


def _target_volumes(cursor: Any, schema_report: dict[str, str]) -> dict[str, int | None]:
    volumes: dict[str, int | None] = {}
    for table, status in schema_report.items():
        if status != "present":
            volumes[table] = None
            continue
        cursor.execute(f"SELECT count(*) FROM {_quote_identifier(table)}")
        volumes[table] = int(cursor.fetchone()[0])
    return volumes


def _audit_metric_rows(report: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (
            "research_question",
            json.dumps(report["research_question"], ensure_ascii=False, sort_keys=True),
        ),
        ("audit_report", json.dumps(report, ensure_ascii=False, sort_keys=True)),
    ]


def run_sync(
    duck_connection: duckdb.DuckDBPyConnection,
    postgres_connection: psycopg.Connection,
    *,
    dry_run: bool,
    batch_size: int = 200,
) -> dict[str, Any]:
    if batch_size < 1:
        raise ValueError("batch_size must be positive")

    source_schema, source_volumes = _source_schema_and_volumes(duck_connection)
    audit_report = build_audit_report(duck_connection)
    with postgres_connection.cursor() as target_cursor:
        target_schema = _target_schema_report(target_cursor)
        target_volumes = _target_volumes(target_cursor, target_schema)
        report: dict[str, Any] = {
            "dry_run": dry_run,
            "writes_performed": 0,
            "source_schema": source_schema,
            "source_volumes": source_volumes,
            "target_schema": target_schema,
            "target_volumes": target_volumes,
            "planned_inserts": sum(source_volumes.values()) + 2,
            "schema_valid": all(status == "present" for status in target_schema.values()),
            "quarantine_raw_rows_synchronized": 0,
        }
        if dry_run:
            return report

        _create_target_schema(postgres_connection)
        target_schema = _target_schema_report(target_cursor)
        if not all(status == "present" for status in target_schema.values()):
            raise RuntimeError(f"Target schema is not writable: {target_schema}")

        target_cursor.execute(
            "CREATE TEMP TABLE IF NOT EXISTS sync_hashes "
            "(row_hash CHAR(64) PRIMARY KEY) ON COMMIT DROP"
        )
        rows_sent = 0
        for table in SYNC_TABLE_COLUMNS:
            target_cursor.execute("TRUNCATE TABLE sync_hashes")
            source_cursor = duck_connection.execute(_source_query(table))
            rows_sent += _insert_batches(
                target_cursor,
                table,
                source_cursor,
                batch_size,
                hash_table="sync_hashes",
            )

        target_cursor.execute("TRUNCATE TABLE sync_hashes")
        metric_rows = _audit_metric_rows(audit_report)
        for start in range(0, len(metric_rows), batch_size):
            batch = metric_rows[start : start + batch_size]
            hashed = [(_row_hash("audit_metrics", row), *row) for row in batch]
            target_cursor.executemany(_insert_sql("audit_metrics"), hashed)
            target_cursor.executemany(
                "INSERT INTO sync_hashes (row_hash) VALUES (%s) "
                "ON CONFLICT (row_hash) DO NOTHING",
                [(row[0],) for row in hashed],
            )
            rows_sent += len(hashed)
        target_cursor.execute(
            'DELETE FROM "audit_metrics" AS target '
            "WHERE NOT EXISTS (SELECT 1 FROM sync_hashes AS source_hashes "
            "WHERE source_hashes.row_hash = target.row_hash)"
        )

        report.update(
            {
                "writes_performed": rows_sent,
                "target_schema": target_schema,
                "target_volumes": _target_volumes(target_cursor, target_schema),
            }
        )
        return report


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Validate schema and volumes without writing")
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--duckdb-path", help="Optional local DuckDB path override")
    return parser


def main() -> int:
    args = _argument_parser().parse_args()
    database_url = get_database_url()
    if not database_url:
        print("DATABASE_URL is required; no connection details were logged.", file=sys.stderr)
        return 2

    duck_connection = None
    postgres_connection = None
    try:
        duck_connection = duckdb.connect(
            str(args.duckdb_path or get_duckdb_path()), read_only=True
        )
        postgres_connection = psycopg.connect(
            database_url, autocommit=False, prepare_threshold=None
        )
        if args.dry_run:
            postgres_connection.execute("SET TRANSACTION READ ONLY")
        else:
            postgres_connection.execute("SET default_transaction_read_only = off")
            postgres_connection.execute("SET transaction_read_only = off")
            postgres_connection.execute("SET statement_timeout = '15min'")
        report = run_sync(
            duck_connection,
            postgres_connection,
            dry_run=args.dry_run,
            batch_size=args.batch_size,
        )
        if args.dry_run:
            postgres_connection.rollback()
        else:
            postgres_connection.commit()
    except Exception as exc:
        # Do not serialize exception messages: driver errors can contain conninfo.
        print(
            json.dumps(
                {
                    "error": "Synchronization failed",
                    "error_type": type(exc).__name__,
                    "dry_run": args.dry_run,
                }
            ),
            file=sys.stderr,
        )
        return 1
    finally:
        if postgres_connection is not None:
            postgres_connection.close()
        if duck_connection is not None:
            duck_connection.close()

    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
