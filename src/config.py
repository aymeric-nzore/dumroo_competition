"""Central configuration for the deterministic local pipeline."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

SNOMED_DIABETES_CODE = "44054006"
METFORMIN_GENERIC_NAME = "metformin"
HBA1C_LOINC_CODE = "4548-4"
HBA1C_TARGET_UNIT = "%"
HBA1C_IFCC_UNIT = "mmol/mol"

# These columns are retained only in the local normalized staging table. The
# anonymous analytical tables use an allow-list and never project them.
PII_COLUMNS = (
    "FIRST",
    "LAST",
    "MAIDEN",
    "ADDRESS",
    "SSN",
    "DRIVERS",
    "PASSPORT",
    "PREFIX",
    "SUFFIX",
    "BIRTHPLACE",
    "CITY",
    "STATE",
    "COUNTY",
    "ZIP",
)

# A stable local fallback keeps the CLI reproducible without a .env file. Real
# deployments must provide HMAC_SECRET_SALT through the environment.
_LOCAL_DEVELOPMENT_SALT = "dumroo-local-deterministic-development-salt"


def get_duckdb_path() -> Path:
    """Return the configured DuckDB path, relative to the invocation cwd."""

    return Path(os.getenv("DUCKDB_PATH", "clinical_data.duckdb")).expanduser()


def get_hmac_secret_salt() -> bytes:
    """Return the keyed-hash secret as bytes."""

    return os.getenv("HMAC_SECRET_SALT", _LOCAL_DEVELOPMENT_SALT).encode("utf-8")


def get_google_api_key() -> str | None:
    return os.getenv("GOOGLE_API_KEY")


def get_supabase_url() -> str | None:
    return os.getenv("SUPABASE_URL")


def get_supabase_service_role_key() -> str | None:
    return os.getenv("SUPABASE_SERVICE_ROLE_KEY")


def get_database_url() -> str | None:
    return os.getenv("DATABASE_URL")
