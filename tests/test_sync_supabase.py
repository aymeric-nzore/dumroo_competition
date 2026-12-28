from __future__ import annotations

import duckdb
import pytest

from src.pipeline.sync_supabase import _insert_batches, _source_query, run_sync


class FakeTargetCursor:
    def __init__(self):
        self.queries = []
        self.batches = []
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def execute(self, query, parameters=None):
        self.queries.append(query)
        self.rows = []
        return self

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else (0,)

    def executemany(self, query, rows):
        self.batches.append((query, list(rows)))


class FakeTargetConnection:
    def __init__(self):
        self.target_cursor = FakeTargetCursor()

    def cursor(self):
        return self.target_cursor


class FakeSourceCursor:
    def __init__(self, rows):
        self.rows = rows
        self.position = 0

    def fetchmany(self, size):
        rows = self.rows[self.position : self.position + size]
        self.position += size
        return rows


def test_dry_run_performs_no_schema_or_batch_writes(
    dataset_factory, pipeline_runner, patient_row
):
    data_dir = dataset_factory(
        patients=[patient_row("p1", "1980-01-01")],
        conditions=[["2010-01-01", "", "p1", "e", "44054006", "Diabetes"]],
        medications=[["2020-01-01", "", "p1", "", "e", "c", "Metformin", "", "", "", "", "", ""]],
        observations=[["2020-01-02", "p1", "e", "4548-4", "HbA1c", "6.0", "%", "Numeric"]],
    )
    _, database = pipeline_runner(data_dir)
    connection = duckdb.connect(str(database), read_only=True)
    postgres = FakeTargetConnection()
    try:
        report = run_sync(connection, postgres, dry_run=True, batch_size=2)
    finally:
        connection.close()

    assert report["writes_performed"] == 0
    assert report["quarantine_raw_rows_synchronized"] == 0
    assert postgres.target_cursor.batches == []
    assert not any(
        query.lstrip().upper().startswith(("INSERT", "CREATE", "UPDATE", "DELETE"))
        for query in postgres.target_cursor.queries
    )


def test_batch_insert_is_limited_to_allowlisted_tables():
    source = FakeSourceCursor(
        [
            ("anon-1", "1980-01-01", None, "F"),
            ("anon-2", "1981-01-01", None, "M"),
            ("anon-3", "1982-01-01", None, "F"),
        ]
    )
    target = FakeTargetCursor()

    sent = _insert_batches(target, "patients_anon", source, batch_size=2)

    assert sent == 3
    assert [len(batch[1]) for batch in target.batches] == [2, 1]
    assert all("patients_anon" in batch[0] for batch in target.batches)
    assert all("ON CONFLICT (row_hash) DO NOTHING" in batch[0] for batch in target.batches)
    with pytest.raises(ValueError):
        _source_query("quarantine_log")


def test_insert_batches_removes_stale_hashes_when_tracking_source_rows():
    source = FakeSourceCursor([("anon-1", "1980-01-01", None, "F")])
    target = FakeTargetCursor()

    sent = _insert_batches(
        target,
        "patients_anon",
        source,
        batch_size=2,
        hash_table="sync_hashes",
    )

    assert sent == 1
    assert any("sync_hashes" in batch[0] for batch in target.batches)
    assert any(
        'DELETE FROM "patients_anon"' in query and "NOT EXISTS" in query
        for query in target.queries
    )
