"""Validated, aggregate-only clinical query specifications."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DiagnosisFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snomed_code: str = Field(min_length=1)
    description: str | None = None


class MedicationFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generic_name: str = Field(min_length=1)
    min_age_at_first_start: int | None = Field(default=18, ge=0)


class LabFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    loinc_code: str = Field(min_length=1)
    operator: Literal[">", ">=", "<", "<=", "="]
    value: float
    unit: str = Field(default="%", min_length=1)
    after_medication_start: bool = True


class ClinicalQuerySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Literal["count_patients"]
    diagnosis: DiagnosisFilter | None = None
    medication: MedicationFilter | None = None
    lab: LabFilter | None = None


class ValidationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: bool
    errors: list[str] = Field(default_factory=list)
    spec: ClinicalQuerySpec | None = None
