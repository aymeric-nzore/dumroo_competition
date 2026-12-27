"""Set-based normalization, deduplication, and referential integrity checks."""

from __future__ import annotations

import duckdb

from ..config import (
    HBA1C_IFCC_UNIT,
    HBA1C_LOINC_CODE,
    HBA1C_TARGET_UNIT,
    METFORMIN_GENERIC_NAME,
    PII_COLUMNS,
)
from .ingest import CSV_SCHEMAS, quote_identifier, record_audit

CLINICAL_TABLES = ("conditions", "medications", "observations")


def _count(connection: duckdb.DuckDBPyConnection, table: str) -> int:
    return connection.execute(f"SELECT count(*) FROM {quote_identifier(table)}").fetchone()[0]


def _date_expression(column: str) -> str:
    quoted = quote_identifier(column)
    trimmed = f"nullif(trim({quoted}), '')"
    # Taking the leading calendar date avoids timezone conversion of timestamps.
    return f"""CASE
        WHEN {trimmed} IS NULL THEN NULL
        WHEN regexp_matches(
            {trimmed},
            '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}([T ].*)?$'
        ) THEN try_cast(substr({trimmed}, 1, 10) AS DATE)
        ELSE try_cast({trimmed} AS DATE)
    END"""


def _date_changed(raw_column: str, parsed_alias: str) -> str:
    raw = quote_identifier(raw_column)
    return (
        f"(nullif(trim({raw}), '') IS NOT NULL AND {parsed_alias} IS NOT NULL "
        f"AND trim({raw}) <> CAST({parsed_alias} AS VARCHAR))"
    )


def _create_dedup_table(connection: duckdb.DuckDBPyConnection, table: str) -> None:
    schema = CSV_SCHEMAS[table]
    connection.execute(
        f"""
        CREATE TABLE dedup_{table} AS
        SELECT *
        FROM raw_{table}
        QUALIFY row_number() OVER (
            PARTITION BY _raw_row_json
            ORDER BY _source_row_number
        ) = 1
        """
    )
    raw_count = _count(connection, f"raw_{table}")
    retained_count = _count(connection, f"dedup_{table}")
    record_audit(
        connection,
        schema.file_name,
        "exact_deduplication",
        raw_count - retained_count,
        {"raw_rows": raw_count, "retained_rows": retained_count},
    )


def _staging_sql(table: str) -> str:
    join_clause = ""
    if table == "patients":
        aliases = f"""
            nullif(trim("Id"), '') AS _patient_id,
            {_date_expression('BIRTHDATE')} AS _birthdate,
            {_date_expression('DEATHDATE')} AS _deathdate
        """
        reason = """
            CASE
                WHEN _patient_id IS NULL THEN 'missing_patient_id'
                WHEN coalesce(_patient_id_count, 0) > 1 THEN 'conflicting_patient_id'
                WHEN nullif(trim("BIRTHDATE"), '') IS NULL THEN 'missing_birthdate'
                WHEN _birthdate IS NULL THEN 'invalid_birthdate'
                WHEN nullif(trim("DEATHDATE"), '') IS NOT NULL
                    AND _deathdate IS NULL THEN 'invalid_deathdate'
                ELSE NULL
            END
        """
        join_clause = """
            LEFT JOIN (
                SELECT nullif(trim("Id"), '') AS patient_id, count(*) AS _patient_id_count
                FROM dedup_patients
                GROUP BY nullif(trim("Id"), '')
            ) AS id_counts ON id_counts.patient_id = _patient_id
        """
    elif table in ("conditions", "medications"):
        aliases = f"""
            nullif(trim("PATIENT"), '') AS _patient_id,
            {_date_expression('START')} AS _start_date,
            {_date_expression('STOP')} AS _stop_date
        """
        if table == "medications":
            aliases += f""",
            CASE
                WHEN lower(coalesce("DESCRIPTION", '')) LIKE '%metformin%'
                THEN '{METFORMIN_GENERIC_NAME}'
                ELSE NULL
            END AS _generic_name
            """
        reason = f"""
            CASE
                WHEN _patient_id IS NULL THEN 'missing_patient_id'
                WHEN nullif(trim("START"), '') IS NULL THEN 'missing_event_date'
                WHEN _start_date IS NULL THEN 'invalid_event_date'
                WHEN nullif(trim("STOP"), '') IS NOT NULL
                    AND _stop_date IS NULL THEN 'invalid_stop_date'
                ELSE NULL
            END
        """
    elif table == "observations":
        aliases = f"""
            nullif(trim("PATIENT"), '') AS _patient_id,
            {_date_expression('DATE')} AS _observation_date,
            (coalesce(trim("CODE"), '') = '{HBA1C_LOINC_CODE}') AS _is_hba1c,
            try_cast(nullif(trim("VALUE"), '') AS DOUBLE) AS _value_numeric,
            lower(trim(coalesce("UNITS", ''))) AS _unit_normalized
        """
        reason = f"""
            CASE
                WHEN _patient_id IS NULL THEN 'missing_patient_id'
                WHEN nullif(trim("DATE"), '') IS NULL THEN 'missing_event_date'
                WHEN _observation_date IS NULL THEN 'invalid_event_date'
                WHEN _is_hba1c
                    AND _unit_normalized NOT IN ('{HBA1C_TARGET_UNIT}', '{HBA1C_IFCC_UNIT}')
                    THEN 'invalid_hba1c_unit'
                WHEN _is_hba1c AND _value_numeric IS NULL THEN 'invalid_hba1c_value'
                ELSE NULL
            END
        """
    else:
        raise ValueError(f"Unknown table: {table}")

    return f"""
        WITH parsed AS (
            SELECT d.*, {aliases}
            FROM dedup_{table} AS d
        )
        SELECT *, {reason} AS quarantine_reason
        FROM parsed
        {join_clause}
    """


def _create_staging_table(connection: duckdb.DuckDBPyConnection, table: str) -> None:
    connection.execute(f"CREATE TEMP TABLE staging_{table} AS {_staging_sql(table)}")


def _record_date_standardization(connection: duckdb.DuckDBPyConnection, table: str) -> None:
    if table == "patients":
        date_columns = (("BIRTHDATE", "_birthdate"), ("DEATHDATE", "_deathdate"))
    elif table == "observations":
        date_columns = (("DATE", "_observation_date"),)
    else:
        date_columns = (("START", "_start_date"), ("STOP", "_stop_date"))
    changed = " OR ".join(_date_changed(raw, parsed) for raw, parsed in date_columns)
    affected = connection.execute(
        f"SELECT count(*) FROM staging_{table} WHERE {changed}"
    ).fetchone()[0]
    record_audit(
        connection,
        CSV_SCHEMAS[table].file_name,
        "date_standardization",
        affected,
        {"date_columns": [raw for raw, _ in date_columns]},
    )


def _record_field_quarantine(connection: duckdb.DuckDBPyConnection, table: str) -> int:
    schema = CSV_SCHEMAS[table]
    reasons = connection.execute(
        f"""
        SELECT quarantine_reason, count(*)
        FROM staging_{table}
        WHERE quarantine_reason IS NOT NULL
        GROUP BY quarantine_reason
        ORDER BY quarantine_reason
        """
    ).fetchall()
    connection.execute(
        f"""
        INSERT INTO quarantine_log
            (quarantine_id, source_file, raw_row_json, reason, rule_name)
        SELECT
            sha256(
                '{schema.file_name}' || ':' || CAST(_source_row_number AS VARCHAR) || ':' ||
                quarantine_reason || ':' || quarantine_reason || ':' ||
                CAST(_raw_row_json AS VARCHAR)
            ),
            '{schema.file_name}', _raw_row_json, quarantine_reason, quarantine_reason
        FROM staging_{table}
        WHERE quarantine_reason IS NOT NULL
        """
    )
    for reason, affected in reasons:
        record_audit(connection, schema.file_name, reason, affected)
    return sum(int(affected) for _, affected in reasons)


def _patient_projection() -> str:
    columns = [
        "_patient_id AS patient_id",
        "_birthdate AS birthdate",
        "_deathdate AS deathdate",
        '"GENDER" AS gender',
    ]
    columns.extend(
        f"{quote_identifier(column)} AS {quote_identifier(column.lower())}"
        for column in PII_COLUMNS
    )
    return ", ".join(columns)


def _clinical_projection(table: str) -> str:
    if table == "conditions":
        return """
            _patient_id AS patient_id,
            _start_date AS start_date,
            _stop_date AS stop_date,
            trim("CODE") AS code,
            trim("DESCRIPTION") AS description
        """
    if table == "medications":
        return """
            _patient_id AS patient_id,
            _start_date AS start_date,
            _stop_date AS stop_date,
            trim("CODE") AS code,
            trim("DESCRIPTION") AS description,
            _generic_name AS generic_name
        """
    if table == "observations":
        return f"""
            _patient_id AS patient_id,
            _observation_date AS observation_date,
            trim("CODE") AS code,
            trim("DESCRIPTION") AS description,
            CASE
                WHEN _is_hba1c AND _unit_normalized = '{HBA1C_IFCC_UNIT}'
                THEN 0.09148 * _value_numeric + 2.152
                ELSE _value_numeric
            END AS numeric_value,
            CASE
                WHEN _is_hba1c THEN '{HBA1C_TARGET_UNIT}'
                ELSE _unit_normalized
            END AS unit
        """
    raise ValueError(f"Unknown clinical table: {table}")


def _check_reconciliation(
    connection: duckdb.DuckDBPyConnection,
    table: str,
    expected: int,
    actual: int,
    quarantine: int,
) -> None:
    if expected != actual + quarantine:
        raise RuntimeError(
            f"Reconciliation failed for {table}: dedup={expected}, "
            f"normalized={actual}, quarantined={quarantine}"
        )


def _finalize_patients(connection: duckdb.DuckDBPyConnection) -> None:
    _record_date_standardization(connection, "patients")
    quarantined = _record_field_quarantine(connection, "patients")
    connection.execute(
        f"""
        CREATE TABLE normalized_patients AS
        SELECT {_patient_projection()}
        FROM staging_patients
        WHERE quarantine_reason IS NULL
        """
    )
    _check_reconciliation(
        connection,
        "patients",
        _count(connection, "dedup_patients"),
        _count(connection, "normalized_patients"),
        quarantined,
    )


def _finalize_clinical_table(connection: duckdb.DuckDBPyConnection, table: str) -> None:
    schema = CSV_SCHEMAS[table]
    _record_date_standardization(connection, table)
    field_quarantined = _record_field_quarantine(connection, table)
    orphan_filter = "s.quarantine_reason IS NULL AND p.patient_id IS NULL"
    orphan_from = f"""
        FROM staging_{table} AS s
        LEFT JOIN normalized_patients AS p ON p.patient_id = s._patient_id
    """
    orphaned = connection.execute(
        f"SELECT count(*) {orphan_from} WHERE {orphan_filter}"
    ).fetchone()[0]
    connection.execute(
        f"""
        INSERT INTO quarantine_log
            (quarantine_id, source_file, raw_row_json, reason, rule_name)
        SELECT
            sha256(
                '{schema.file_name}' || ':' || CAST(s._source_row_number AS VARCHAR) || ':' ||
                'orphan_patient' || ':referential_integrity:' ||
                CAST(s._raw_row_json AS VARCHAR)
            ),
            '{schema.file_name}', s._raw_row_json, 'orphan_patient', 'referential_integrity'
        {orphan_from}
        WHERE {orphan_filter}
        """
    )
    record_audit(
        connection,
        schema.file_name,
        "referential_integrity",
        orphaned,
        {"reason": "orphan_patient"},
    )

    event_date = "_observation_date" if table == "observations" else "_start_date"
    chronology_filter = f"""
        s.quarantine_reason IS NULL
        AND p.patient_id IS NOT NULL
        AND s.{event_date} < p.birthdate
    """
    chronology_count = connection.execute(
        f"SELECT count(*) {orphan_from} WHERE {chronology_filter}"
    ).fetchone()[0]
    connection.execute(
        f"""
        INSERT INTO quarantine_log
            (quarantine_id, source_file, raw_row_json, reason, rule_name)
        SELECT
            sha256(
                '{schema.file_name}' || ':' || CAST(s._source_row_number AS VARCHAR) || ':' ||
                'event_before_birth' || ':chronology_integrity:' ||
                CAST(s._raw_row_json AS VARCHAR)
            ),
            '{schema.file_name}', s._raw_row_json, 'event_before_birth', 'chronology_integrity'
        {orphan_from}
        WHERE {chronology_filter}
        """
    )
    record_audit(
        connection,
        schema.file_name,
        "chronology_integrity",
        chronology_count,
        {"reason": "event_before_birth"},
    )

    connection.execute(
        f"""
        CREATE TABLE normalized_{table} AS
        SELECT {_clinical_projection(table)}
        FROM staging_{table} AS s
        JOIN normalized_patients AS p ON p.patient_id = s._patient_id
        WHERE s.quarantine_reason IS NULL
          AND s.{event_date} >= p.birthdate
        """
    )
    _check_reconciliation(
        connection,
        table,
        _count(connection, f"dedup_{table}"),
        _count(connection, f"normalized_{table}"),
        field_quarantined + orphaned + chronology_count,
    )


def normalize_pipeline(connection: duckdb.DuckDBPyConnection) -> None:
    """Normalize all tables and reconcile every retained or quarantined row."""

    connection.execute("BEGIN TRANSACTION")
    try:
        for table in CSV_SCHEMAS:
            _create_dedup_table(connection, table)
        for table in CSV_SCHEMAS:
            _create_staging_table(connection, table)

        medications_mapped = connection.execute(
            "SELECT count(*) FROM staging_medications WHERE _generic_name = ?",
            [METFORMIN_GENERIC_NAME],
        ).fetchone()[0]
        record_audit(
            connection,
            CSV_SCHEMAS["medications"].file_name,
            "metformin_normalization",
            medications_mapped,
            {"generic_name": METFORMIN_GENERIC_NAME},
        )
        hba1c_converted = connection.execute(
            f"""
            SELECT count(*)
            FROM staging_observations
            WHERE _is_hba1c AND _unit_normalized = ? AND quarantine_reason IS NULL
            """,
            [HBA1C_IFCC_UNIT],
        ).fetchone()[0]
        record_audit(
            connection,
            CSV_SCHEMAS["observations"].file_name,
            "hba1c_ifcc_to_dcct",
            hba1c_converted,
            {"formula": "percent = 0.09148 * mmol_per_mol + 2.152"},
        )

        _finalize_patients(connection)
        for table in CLINICAL_TABLES:
            _finalize_clinical_table(connection, table)
        for table in CSV_SCHEMAS:
            connection.execute(f"DROP TABLE staging_{table}")
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
