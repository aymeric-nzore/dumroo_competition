"""Aggregate-only HbA1c trajectories from normalized anonymous tables."""

from __future__ import annotations

import calendar
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from ..config import (
    HBA1C_LOINC_CODE,
    HBA1C_TARGET_UNIT,
    METFORMIN_GENERIC_NAME,
    SNOMED_DIABETES_CODE,
)

SUPPRESSION_MESSAGE = "Data suppressed: fewer than 10 patients"
EMPTY_PERIOD_MESSAGE = "No eligible measurements in this period"
CATEGORY_LABELS = ("< 5.7%", "5.7–7%", "> 7%")
VALID_WINDOWS = {"6", "12", "24", "all"}


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _subtract_months(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 - months
    year, month_index = divmod(month_index, 12)
    month = month_index + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _bin_start(value: date, bin_months: int) -> date:
    month = ((value.month - 1) // bin_months) * bin_months + 1
    return date(value.year, month, 1)


def _period_end(start: date, bin_months: int) -> date:
    return _subtract_months(start, -bin_months) - timedelta(days=1)


def _period_label(start: date, bin_months: int) -> str:
    if bin_months == 3:
        return f"{start.year}-Q{((start.month - 1) // 3) + 1}"
    return f"{start.year}-H{1 if start.month <= 6 else 2}"


def _period_starts(start: date, end: date, bin_months: int) -> list[date]:
    current = _bin_start(start, bin_months)
    last = _bin_start(end, bin_months)
    starts = []
    while current <= last:
        starts.append(current)
        current = _subtract_months(current, -bin_months)
    return starts


def _category(value: float) -> str:
    if value < 5.7:
        return "< 5.7%"
    if value <= 7.0:
        return "5.7–7%"
    return "> 7%"


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _rounded(value: float) -> float:
    return round(float(value), 2)


def _cohort_cte(dialect: str) -> str:
    if dialect == "duckdb":
        age_expression = "p.birthdate + INTERVAL 18 YEARS"
    elif dialect == "postgresql":
        age_expression = "p.birthdate + INTERVAL '18 years'"
    else:
        raise ValueError(f"Unsupported SQL dialect: {dialect}")

    return f"""
        WITH first_metformin AS (
            SELECT anon_id, min(start_date) AS first_start
            FROM medications_anon
            WHERE generic_name = '{METFORMIN_GENERIC_NAME}'
            GROUP BY anon_id
        ),
        diabetes_patients AS (
            SELECT DISTINCT anon_id
            FROM conditions_anon
            WHERE code = '{SNOMED_DIABETES_CODE}'
        ),
        cohort AS (
            SELECT p.anon_id, f.first_start
            FROM patients_anon p
            JOIN first_metformin f ON f.anon_id = p.anon_id
            JOIN diabetes_patients d ON d.anon_id = p.anon_id
            WHERE f.first_start >= {age_expression}
        )
    """


def _load_source(
    connection: Any, dialect: str
) -> tuple[int, list[tuple[Any, Any, Any]]]:
    cte = _cohort_cte(dialect)
    total_cohort = int(
        connection.execute(
            cte + " SELECT count(DISTINCT anon_id) FROM cohort"
        ).fetchone()[0]
    )
    rows = connection.execute(
        cte
        + f"""
        SELECT c.anon_id, o.observation_date, o.numeric_value
        FROM cohort c
        JOIN observations_anon o ON o.anon_id = c.anon_id
        WHERE o.code = '{HBA1C_LOINC_CODE}'
          AND o.unit = '{HBA1C_TARGET_UNIT}'
          AND o.numeric_value IS NOT NULL
          AND o.observation_date > c.first_start
        """
    ).fetchall()
    return total_cohort, rows


def _kpi(value: float | int | None, count: int, unit: str) -> dict[str, Any]:
    if count < 10:
        return {
            "value": None,
            "status": "suppressed",
            "message": SUPPRESSION_MESSAGE,
            "unit": unit,
        }
    if value is None:
        return {
            "value": None,
            "status": "empty",
            "message": "No eligible measurements in the selected window",
            "unit": unit,
        }
    return {"value": value, "status": "ok", "message": None, "unit": unit}


def _category_result(
    label: str,
    count: int,
    *,
    status: str = "ok",
    message: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    return {
        "category": label,
        "count": count if status == "ok" else None,
        "status": status,
        "message": message,
        "reason": reason,
    }


def _public_period(
    start: date,
    values: list[float],
    bin_months: int,
) -> dict[str, Any]:
    end = _period_end(start, bin_months)
    base = {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "label": _period_label(start, bin_months),
    }
    if not values:
        return {
            **base,
            "patient_count": 0,
            "median": None,
            "q1": None,
            "q3": None,
            "status": "empty",
            "message": EMPTY_PERIOD_MESSAGE,
            "categories": [
                _category_result(
                    label,
                    0,
                    status="empty",
                    message=EMPTY_PERIOD_MESSAGE,
                    reason="empty",
                )
                for label in CATEGORY_LABELS
            ],
        }

    category_counts = {label: 0 for label in CATEGORY_LABELS}
    for value in values:
        category_counts[_category(value)] += 1

    if len(values) < 10:
        return {
            **base,
            "patient_count": None,
            "median": None,
            "q1": None,
            "q3": None,
            "status": "suppressed",
            "message": SUPPRESSION_MESSAGE,
            "categories": [
                _category_result(
                    label,
                    category_counts[label],
                    status="suppressed",
                    message=SUPPRESSION_MESSAGE,
                    reason="primary",
                )
                for label in CATEGORY_LABELS
            ],
        }

    categories = [
        _category_result(
            label,
            category_counts[label],
            status="ok" if category_counts[label] >= 10 else "suppressed",
            message=None
            if category_counts[label] >= 10
            else SUPPRESSION_MESSAGE,
            reason=None
            if category_counts[label] >= 10
            else "primary",
        )
        for label in CATEGORY_LABELS
    ]
    suppressed = [category for category in categories if category["status"] == "suppressed"]
    if len(suppressed) == 1:
        visible = [category for category in categories if category["status"] == "ok"]
        secondary = min(visible, key=lambda category: category["count"])
        secondary["status"] = "suppressed"
        secondary["count"] = None
        secondary["message"] = SUPPRESSION_MESSAGE
        secondary["reason"] = "secondary"

    return {
        **base,
        "patient_count": len(values),
        "median": _rounded(_percentile(values, 0.5)),
        "q1": _rounded(_percentile(values, 0.25)),
        "q3": _rounded(_percentile(values, 0.75)),
        "status": "ok",
        "message": None,
        "categories": categories,
    }


def _research_insights(
    kpis: dict[str, Any], periods: list[dict[str, Any]], has_observations: bool
) -> list[str]:
    insights = []
    total = kpis["total_cohort"]
    follow_up = kpis["with_follow_up"]
    global_median = kpis["global_median"]
    change = kpis["median_change"]
    if total["status"] == "ok":
        insights.append(f"The selected cohort includes {total['value']} patients.")
    if follow_up["status"] == "ok":
        insights.append(
            f"{follow_up['value']} patients have post-metformin HbA1c follow-up in the selected window."
        )
    if global_median["status"] == "ok":
        insights.append(f"The global median HbA1c is {global_median['value']}%.")
    if change["status"] == "ok":
        insights.append(
            f"The median difference between {change['first_period']} and "
            f"{change['last_period']} is {change['value']:+.2f} percentage points."
        )
    if not has_observations:
        insights.append("No eligible post-metformin HbA1c measurements were found.")
    if any(period["status"] == "suppressed" for period in periods):
        insights.append("Some periods are suppressed because fewer than 10 patients are available.")
    if any(period["status"] == "empty" for period in periods):
        insights.append("Empty periods are shown without interpolation.")
    return insights


def build_trajectory(
    connection: Any,
    *,
    bin_months: int = 3,
    window: str | int = "12",
    dialect: str = "duckdb",
    window_months: str | int | None = None,
) -> dict[str, Any]:
    """Build aggregate trajectory statistics without returning patient-level rows."""

    bin_months = int(bin_months)
    if bin_months not in {3, 6}:
        raise ValueError("bin_months must be 3 or 6")
    selected_window = str(window_months if window_months is not None else window).lower()
    if selected_window not in VALID_WINDOWS:
        raise ValueError("window must be 6, 12, 24, or all")

    total_cohort, source_rows = _load_source(connection, dialect)
    observations = [
        (_as_date(observation_date), float(value), str(patient))
        for patient, observation_date, value in source_rows
        if value is not None and math.isfinite(float(value))
    ]
    reference_date = max((row[0] for row in observations), default=None)
    if reference_date is None:
        window_start = None
        selected_observations = []
    elif selected_window == "all":
        window_start = min(row[0] for row in observations)
        selected_observations = observations
    else:
        window_start = _subtract_months(reference_date, int(selected_window))
        selected_observations = [
            row for row in observations if window_start <= row[0] <= reference_date
        ]

    period_patients: dict[date, dict[str, tuple[date, float]]] = defaultdict(dict)
    latest_by_patient: dict[str, tuple[date, float]] = {}
    for observation_date, value, patient in selected_observations:
        start = _bin_start(observation_date, bin_months)
        current = period_patients[start].get(patient)
        candidate = (observation_date, value)
        if current is None or candidate > current:
            period_patients[start][patient] = candidate
        current_latest = latest_by_patient.get(patient)
        if current_latest is None or candidate > current_latest:
            latest_by_patient[patient] = candidate

    if reference_date is None:
        period_starts: list[date] = []
    else:
        period_starts = _period_starts(window_start, reference_date, bin_months)

    periods = [
        _public_period(
            start,
            [value for _, value in period_patients.get(start, {}).values()],
            bin_months,
        )
        for start in period_starts
    ]

    follow_up_count = len(latest_by_patient)
    global_values = [value for _, value in latest_by_patient.values()]
    global_median = (
        _rounded(_percentile(global_values, 0.5)) if global_values else None
    )
    comparable = [
        period
        for period in periods
        if period["status"] == "ok" and period["median"] is not None
    ]
    if len(comparable) >= 2:
        first = comparable[0]
        last = comparable[-1]
        change_value = _rounded(last["median"] - first["median"])
        change_kpi = {
            "value": change_value,
            "status": "ok",
            "message": None,
            "unit": "percentage points",
            "first_period": first["label"],
            "last_period": last["label"],
        }
    else:
        suppressed = any(period["status"] == "suppressed" for period in periods)
        change_kpi = {
            "value": None,
            "status": "suppressed" if suppressed else "insufficient",
            "message": SUPPRESSION_MESSAGE
            if suppressed
            else "At least two unmasked periods are required",
            "unit": "percentage points",
            "first_period": None,
            "last_period": None,
        }

    kpis = {
        "total_cohort": _kpi(total_cohort, total_cohort, "patients"),
        "with_follow_up": _kpi(follow_up_count, follow_up_count, "patients"),
        "global_median": _kpi(global_median, follow_up_count, "%"),
        "median_change": change_kpi,
    }
    metadata = {
        "cohort_rules": {
            "diagnosis_snomed_code": SNOMED_DIABETES_CODE,
            "medication_generic_name": METFORMIN_GENERIC_NAME,
            "minimum_age_at_first_metformin_years": 18,
            "hba1c_loinc_code": HBA1C_LOINC_CODE,
            "hba1c_unit": HBA1C_TARGET_UNIT,
            "hba1c_timing": "strictly after the first metformin start",
            "official_question_threshold_applied": False,
        },
        "deduplication_rule": (
            "For each patient and period, keep the latest valid HbA1c measurement; "
            "exact date ties use the highest numeric value for determinism."
        ),
        "empty_period_rule": "Empty periods have null statistics and are not interpolated.",
        "iqr_rule": "25th–75th percentile with linear interpolation.",
        "window_rule": (
            "Numeric windows end on the latest eligible HbA1c date in the data; "
            "all uses the full available range."
        ),
        "category_rules": {
            "< 5.7%": "value < 5.7",
            "5.7–7%": "5.7 <= value <= 7",
            "> 7%": "value > 7",
        },
        "suppression_message": SUPPRESSION_MESSAGE,
        "secondary_suppression": (
            "If only one category is masked, one additional category is masked "
            "to prevent derivation from the period total."
        ),
    }
    return {
        "bin_months": bin_months,
        "window": selected_window,
        "reference_date": reference_date.isoformat() if reference_date else None,
        "window_start": window_start.isoformat() if window_start else None,
        "status": "empty" if not observations else "ok",
        "kpis": kpis,
        "periods": periods,
        "metadata": metadata,
        "research_insights": _research_insights(kpis, periods, bool(observations)),
    }


calculate_trajectory = build_trajectory
