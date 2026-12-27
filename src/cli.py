"""Command-line entry point for the deterministic local pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import duckdb

from .config import get_duckdb_path
from .pipeline.ingest import ingest_csv_files
from .pipeline.metrics import build_audit_report, write_audit_report
from .pipeline.normalize import normalize_pipeline
from .pipeline.privacy import privacy_pipeline


def run_pipeline(
    data_dir: str | Path,
    shift_dates: bool = False,
    db_path: str | Path | None = None,
    audit_report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run ingest -> normalize -> privacy -> metrics and return the JSON audit."""

    database_path = Path(db_path) if db_path is not None else get_duckdb_path()
    database_path = database_path.expanduser()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(database_path))
    try:
        print("[1/4] Ingestion CSV et quarantaine", file=sys.stderr, flush=True)
        ingest_csv_files(connection, data_dir)
        print("[2/4] Normalisation et intégrité référentielle", file=sys.stderr, flush=True)
        normalize_pipeline(connection)
        print("[3/4] Pseudonymisation", file=sys.stderr, flush=True)
        privacy_pipeline(connection, shift_dates=shift_dates)
        print("[4/4] Métriques et rapport d'audit", file=sys.stderr, flush=True)
        report = build_audit_report(connection)
    finally:
        connection.close()

    if audit_report_path is None:
        audit_report_path = database_path.with_name("audit_report.json")
    write_audit_report(report, audit_report_path)
    return report


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, help="Directory containing the four source CSVs")
    parser.add_argument(
        "--shift-dates",
        action="store_true",
        help="Apply a deterministic per-patient date shift in [-365, +365] days",
    )
    parser.add_argument(
        "--audit-report",
        help="Optional output path for the PII-free JSON audit report",
    )
    return parser


def main() -> None:
    args = _argument_parser().parse_args()
    report = run_pipeline(
        data_dir=args.data_dir,
        shift_dates=args.shift_dates,
        audit_report_path=args.audit_report,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
