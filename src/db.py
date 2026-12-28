"""Database connections for local DuckDB and Supabase PostgreSQL."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import duckdb
import psycopg

from .config import get_database_url, get_duckdb_path


def get_data_backend() -> str:
    """Return the configured backend without changing local defaults."""

    value = os.getenv("DATA_BACKEND", "duckdb").strip().lower()
    if value in {"supabase", "postgres", "postgresql"}:
        return "postgresql"
    if value == "duckdb":
        return "duckdb"
    raise ValueError("DATA_BACKEND must be 'duckdb' or 'supabase'")


def get_sql_dialect() -> str:
    """Return the SQL dialect used by the active backend."""

    return "postgresql" if get_data_backend() == "postgresql" else "duckdb"


def connect_database(*, duckdb_path: str | Path | None = None) -> Any:
    """Open a read-only connection to the selected analytical backend."""

    if get_data_backend() == "postgresql":
        database_url = get_database_url()
        if not database_url:
            raise RuntimeError("DATABASE_URL is required for the Supabase backend")
        connection = psycopg.connect(
            database_url, autocommit=False, prepare_threshold=None
        )
        try:
            connection.execute("SET TRANSACTION READ ONLY")
        except Exception:
            connection.close()
            raise
        return connection

    path = duckdb_path if duckdb_path is not None else get_duckdb_path()
    return duckdb.connect(str(path), read_only=True)
