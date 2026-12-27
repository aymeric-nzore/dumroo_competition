from __future__ import annotations

import csv
from pathlib import Path
from typing import Callable

import pytest

from src.cli import run_pipeline
from src.pipeline.ingest import CSV_SCHEMAS


def _patient_row(patient_id: str, birthdate: str) -> list[str]:
    row = {column: "" for column in CSV_SCHEMAS["patients"].columns}
    row.update({"Id": patient_id, "BIRTHDATE": birthdate, "FIRST": "Test", "LAST": "Patient"})
    return [row[column] for column in CSV_SCHEMAS["patients"].columns]


def _write_dataset(
    directory: Path,
    *,
    patients: list[list[str]],
    conditions: list[list[str]],
    medications: list[list[str]],
    observations: list[list[str]],
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    rows = {
        "patients": patients,
        "conditions": conditions,
        "medications": medications,
        "observations": observations,
    }
    for table, schema in CSV_SCHEMAS.items():
        with (directory / schema.file_name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(schema.columns)
            writer.writerows(rows[table])
    return directory


@pytest.fixture
def patient_row() -> Callable[[str, str], list[str]]:
    return _patient_row


@pytest.fixture
def dataset_factory(tmp_path: Path) -> Callable[..., Path]:
    counter = 0

    def factory(**kwargs) -> Path:
        nonlocal counter
        counter += 1
        return _write_dataset(tmp_path / f"dataset_{counter}", **kwargs)

    return factory


@pytest.fixture
def pipeline_runner(tmp_path: Path) -> Callable[..., tuple[dict, Path]]:
    counter = 0

    def run(data_dir: Path, *, shift_dates: bool = False) -> tuple[dict, Path]:
        nonlocal counter
        counter += 1
        database = tmp_path / f"pipeline_{counter}.duckdb"
        report = run_pipeline(
            data_dir,
            shift_dates=shift_dates,
            db_path=database,
            audit_report_path=tmp_path / f"audit_{counter}.json",
        )
        return report, database

    return run
