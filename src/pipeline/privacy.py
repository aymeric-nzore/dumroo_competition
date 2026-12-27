"""Deterministic pseudonymization and optional per-patient date shifting."""

from __future__ import annotations

import hashlib
import hmac

import duckdb

from ..config import PII_COLUMNS, get_hmac_secret_salt
from .ingest import CSV_SCHEMAS, quote_identifier, record_audit


def _count(connection: duckdb.DuckDBPyConnection, table: str) -> int:
    return connection.execute(f"SELECT count(*) FROM {quote_identifier(table)}").fetchone()[0]


def _anon_id(secret: bytes, patient_id: str) -> str:
    return hmac.new(secret, patient_id.encode("utf-8"), hashlib.sha256).hexdigest()


def _date_shift(anon_id: str) -> int:
    digest = hashlib.sha256(anon_id.encode("ascii")).digest()
    return int.from_bytes(digest, byteorder="big", signed=False) % 731 - 365


def _shifted_date(column: str, shift_dates: bool) -> str:
    if not shift_dates:
        return column
    return f"{column} + (date_shift * INTERVAL 1 DAY)"


def _create_identity_map(connection: duckdb.DuckDBPyConnection) -> int:
    connection.execute(
        """
        CREATE TABLE patient_identity_map (
            patient_id VARCHAR PRIMARY KEY,
            anon_id VARCHAR NOT NULL UNIQUE,
            date_shift INTEGER NOT NULL
        )
        """
    )
    secret = get_hmac_secret_salt()
    patient_ids = connection.execute(
        "SELECT patient_id FROM normalized_patients ORDER BY patient_id"
    ).fetchall()
    rows: list[tuple[str, str, int]] = []
    for (patient_id,) in patient_ids:
        anon_id = _anon_id(secret, patient_id)
        rows.append((patient_id, anon_id, _date_shift(anon_id)))
    if rows:
        connection.executemany(
            """
            INSERT INTO patient_identity_map (patient_id, anon_id, date_shift)
            VALUES (?, ?, ?)
            """,
            rows,
        )
    return len(rows)


def _create_anonymous_tables(connection: duckdb.DuckDBPyConnection, shift_dates: bool) -> None:
    birthdate = _shifted_date("p.birthdate", shift_dates).replace(
        "date_shift", "m.date_shift"
    )
    deathdate = _shifted_date("p.deathdate", shift_dates).replace(
        "date_shift", "m.date_shift"
    )
    connection.execute(
        f"""
        CREATE TABLE patients_anon AS
        SELECT
            m.anon_id,
            {birthdate} AS birthdate,
            {deathdate} AS deathdate,
            p.gender
        FROM normalized_patients AS p
        JOIN patient_identity_map AS m ON m.patient_id = p.patient_id
        """
    )

    for table in ("conditions", "medications", "observations"):
        normalized = f"normalized_{table}"
        if table == "conditions":
            start_date = _shifted_date("c.start_date", shift_dates).replace(
                "date_shift", "m.date_shift"
            )
            stop_date = _shifted_date("c.stop_date", shift_dates).replace(
                "date_shift", "m.date_shift"
            )
            projection = f"""
                m.anon_id,
                {start_date} AS start_date,
                {stop_date} AS stop_date,
                c.code,
                c.description
            """
        elif table == "medications":
            start_date = _shifted_date("c.start_date", shift_dates).replace(
                "date_shift", "m.date_shift"
            )
            stop_date = _shifted_date("c.stop_date", shift_dates).replace(
                "date_shift", "m.date_shift"
            )
            projection = f"""
                m.anon_id,
                {start_date} AS start_date,
                {stop_date} AS stop_date,
                c.code,
                c.description,
                c.generic_name
            """
        else:
            observation_date = _shifted_date("c.observation_date", shift_dates).replace(
                "date_shift", "m.date_shift"
            )
            projection = f"""
                m.anon_id,
                {observation_date} AS observation_date,
                c.code,
                c.description,
                c.numeric_value,
                c.unit
            """
        connection.execute(
            f"""
            CREATE TABLE {table}_anon AS
            SELECT {projection}
            FROM {normalized} AS c
            JOIN patient_identity_map AS m ON m.patient_id = c.patient_id
            """
        )


def _record_privacy_audit(
    connection: duckdb.DuckDBPyConnection,
    patient_count: int,
    shift_dates: bool,
) -> None:
    record_audit(
        connection,
        "patients.csv",
        "pii_suppression",
        patient_count,
        {"columns_suppressed": list(PII_COLUMNS), "columns_count": len(PII_COLUMNS)},
    )
    record_audit(
        connection,
        "patients.csv",
        "pseudonymization",
        patient_count,
        {"algorithm": "HMAC-SHA256", "identifier": "anon_id"},
    )
    for table in CSV_SCHEMAS:
        if shift_dates:
            if table == "patients":
                date_columns = ("birthdate", "deathdate")
            elif table == "observations":
                date_columns = ("observation_date",)
            else:
                date_columns = ("start_date", "stop_date")
            has_date = " OR ".join(f"a.{column} IS NOT NULL" for column in date_columns)
            affected = connection.execute(
                f"""
                SELECT count(*)
                FROM {table}_anon AS a
                JOIN patient_identity_map AS m ON m.anon_id = a.anon_id
                WHERE m.date_shift <> 0 AND ({has_date})
                """
            ).fetchone()[0]
            details = {"enabled": True, "range_days": [-365, 365]}
        else:
            affected = 0
            details = {"enabled": False}
        record_audit(
            connection,
            CSV_SCHEMAS[table].file_name,
            "date_shifting",
            affected,
            details,
        )


def privacy_pipeline(
    connection: duckdb.DuckDBPyConnection,
    shift_dates: bool = False,
) -> None:
    """Create allow-listed anonymous tables without dropping any valid row."""

    connection.execute("BEGIN TRANSACTION")
    try:
        patient_count = _create_identity_map(connection)
        _create_anonymous_tables(connection, shift_dates)
        for table in CSV_SCHEMAS:
            normalized_count = _count(connection, f"normalized_{table}")
            anonymous_count = _count(connection, f"{table}_anon")
            if normalized_count != anonymous_count:
                raise RuntimeError(
                    f"Privacy projection dropped rows for {table}: "
                    f"normalized={normalized_count}, anonymous={anonymous_count}"
                )
        _record_privacy_audit(connection, patient_count, shift_dates)
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
