from __future__ import annotations

import duckdb
import pytest
from fastapi.testclient import TestClient

from src.analytics.trajectory import SUPPRESSION_MESSAGE, build_trajectory
from src.api.main import app


@pytest.fixture
def connection():
    connection = duckdb.connect()
    connection.execute(
        """
        CREATE TABLE patients_anon (
            anon_id VARCHAR, birthdate DATE, deathdate DATE, gender VARCHAR
        );
        CREATE TABLE conditions_anon (
            anon_id VARCHAR, start_date DATE, stop_date DATE, code VARCHAR, description VARCHAR
        );
        CREATE TABLE medications_anon (
            anon_id VARCHAR, start_date DATE, stop_date DATE, code VARCHAR,
            description VARCHAR, generic_name VARCHAR
        );
        CREATE TABLE observations_anon (
            anon_id VARCHAR, observation_date DATE, code VARCHAR, description VARCHAR,
            numeric_value DOUBLE, unit VARCHAR
        );
        """
    )
    yield connection
    connection.close()


def _add_patient(
    connection,
    patient: str,
    observations: list[tuple[str, float]] | None = None,
    *,
    metformin_date: str = "2020-01-01",
    birthdate: str = "1980-01-01",
):
    connection.execute(
        "INSERT INTO patients_anon VALUES (?, ?, NULL, 'F')",
        [patient, birthdate],
    )
    connection.execute(
        "INSERT INTO conditions_anon VALUES (?, '2010-01-01', NULL, '44054006', 'Diabetes')",
        [patient],
    )
    connection.execute(
        """
        INSERT INTO medications_anon
        VALUES (?, ?, NULL, 'rxnorm', 'Metformin', 'metformin')
        """,
        [patient, metformin_date],
    )
    for observation_date, value in observations or []:
        connection.execute(
            """
            INSERT INTO observations_anon
            VALUES (?, ?, '4548-4', 'HbA1c', ?, '%')
            """,
            [patient, observation_date, value],
        )


def _add_cohort(connection, count: int, observations: list[tuple[str, float]]):
    for index in range(count):
        _add_patient(connection, f"patient_{index}", observations)


def _period(report, start: str):
    return next(period for period in report["periods"] if period["period_start"] == start)


def test_period_with_ten_patients_is_visible(connection):
    _add_cohort(connection, 10, [("2020-02-01", 6.0)])

    report = build_trajectory(connection, window="all")

    period = _period(report, "2020-01-01")
    assert period["status"] == "ok"
    assert period["patient_count"] == 10
    assert period["median"] == 6.0
    assert period["q1"] == 6.0
    assert period["q3"] == 6.0
    assert report["kpis"]["total_cohort"]["value"] == 10
    assert report["kpis"]["with_follow_up"]["value"] == 10
    assert report["kpis"]["global_median"]["value"] == 6.0


def test_period_below_ten_is_masked(connection):
    _add_patient(connection, "patient_1", [("2020-02-01", 6.0)])

    report = build_trajectory(connection, window="all")

    period = _period(report, "2020-01-01")
    assert period["status"] == "suppressed"
    assert period["patient_count"] is None
    assert period["median"] is None
    assert period["q1"] is None
    assert period["q3"] is None
    assert all(
        category["status"] == "suppressed"
        and category["count"] is None
        and category["message"] == SUPPRESSION_MESSAGE
        for category in period["categories"]
    )


def test_empty_period_is_not_interpolated(connection):
    _add_cohort(
        connection,
        10,
        [("2020-02-01", 6.0), ("2020-10-01", 8.0)],
    )

    report = build_trajectory(connection, window="all", bin_months=3)

    empty = _period(report, "2020-04-01")
    assert empty["status"] == "empty"
    assert empty["patient_count"] == 0
    assert empty["median"] is None
    assert empty["q1"] is None
    assert empty["q3"] is None
    assert _period(report, "2020-10-01")["median"] == 8.0


def test_latest_measurement_per_patient_and_period_is_used(connection):
    _add_cohort(
        connection,
        10,
        [("2020-02-01", 6.0), ("2020-03-01", 8.0)],
    )

    report = build_trajectory(connection, window="all")

    period = _period(report, "2020-01-01")
    assert period["patient_count"] == 10
    assert period["median"] == 8.0
    high = next(category for category in period["categories"] if category["category"] == "> 7%")
    assert high["status"] == "ok"
    assert high["count"] == 10


def test_same_day_metformin_observations_are_excluded(connection):
    for index in range(10):
        _add_patient(
            connection,
            f"patient_{index}",
            [("2020-01-01", 9.0), ("2020-01-02", 6.0)],
        )
    _add_patient(connection, "same_day_only", [("2020-01-01", 9.0)])

    report = build_trajectory(connection, window="all")

    period = _period(report, "2020-01-01")
    assert period["patient_count"] == 10
    assert period["median"] == 6.0
    assert report["kpis"]["with_follow_up"]["value"] == 10


def test_secondary_suppression_prevents_category_derivation(connection):
    _add_patient(connection, "low", [("2020-02-01", 5.0)])
    for index in range(12):
        _add_patient(connection, f"middle_{index}", [("2020-02-01", 6.0)])
    for index in range(10):
        _add_patient(connection, f"high_{index}", [("2020-02-01", 8.0)])

    report = build_trajectory(connection, window="all")

    period = _period(report, "2020-01-01")
    categories = {category["category"]: category for category in period["categories"]}
    assert period["patient_count"] == 23
    assert categories["< 5.7%"]["status"] == "suppressed"
    assert categories["< 5.7%"]["reason"] == "primary"
    assert categories["5.7–7%"]["status"] == "ok"
    assert categories["5.7–7%"]["count"] == 12
    assert categories["> 7%"]["status"] == "suppressed"
    assert categories["> 7%"]["reason"] == "secondary"
    assert categories["> 7%"]["count"] is None


def test_trajectory_endpoint_returns_only_aggregates(tmp_path, monkeypatch):
    database = tmp_path / "trajectory.duckdb"
    connection = duckdb.connect(str(database))
    connection.execute(
        """
        CREATE TABLE patients_anon (anon_id VARCHAR, birthdate DATE, deathdate DATE, gender VARCHAR);
        CREATE TABLE conditions_anon (anon_id VARCHAR, start_date DATE, stop_date DATE, code VARCHAR, description VARCHAR);
        CREATE TABLE medications_anon (anon_id VARCHAR, start_date DATE, stop_date DATE, code VARCHAR, description VARCHAR, generic_name VARCHAR);
        CREATE TABLE observations_anon (anon_id VARCHAR, observation_date DATE, code VARCHAR, description VARCHAR, numeric_value DOUBLE, unit VARCHAR);
        """
    )
    _add_cohort(connection, 10, [("2020-02-01", 6.0)])
    connection.close()
    monkeypatch.setattr(app.state, "db_path", str(database), raising=False)
    monkeypatch.setenv("DATA_BACKEND", "duckdb")

    with TestClient(app) as client:
        response = client.get("/analytics/trajectory?bin_months=3&window=all")
        invalid = client.get("/analytics/trajectory?bin_months=4&window=all")

    assert response.status_code == 200
    assert response.json()["kpis"]["total_cohort"]["value"] == 10
    assert "anon_id" not in response.text
    assert "patient_0" not in response.text
    assert invalid.status_code == 422
