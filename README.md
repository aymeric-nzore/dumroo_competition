# Dumroo Clinical Platform

Deterministic clinical-data pipeline, validated LangGraph queries, and a FastAPI API.

## Local development

```bash
uv sync
uv run python -m src.cli --data-dir ./coherent-clinical-data-csv/coherent-clinical-data-csv
uv run pytest
uv run uvicorn src.api.main:app --reload
```

Copy `.env.example` to `.env` and provide local secrets. Never commit `.env`, CSV files, or DuckDB databases.

## Repository layout

- `src/pipeline/`: deterministic DuckDB ingest, normalization, privacy, and metrics.
- `src/agent/`: Pydantic/LangGraph query generation and auto-repair.
- `src/api/`: FastAPI application.
- `api/`: Vercel Python serverless entrypoint, mounted below `/api`.
- `frontend/`: reserved for the Next.js frontend, which is not implemented yet.
- `tests/`: pipeline, agent, and API tests.

## Vercel deployment

Use two Vercel projects from this repository:

1. **Backend**: root directory `.`, Python framework/other, and the `api/[...path].py` serverless entrypoint. Install `requirements.txt` through the Python build. Configure `GOOGLE_API_KEY`, `HMAC_SECRET_SALT`, and the production database settings in Vercel environment variables.
2. **Frontend**: after the Next.js app is added, set its root directory to `frontend` and configure `NEXT_PUBLIC_API_URL` with the backend URL.

**Persistent data requirement:** local DuckDB files and CSV ingestion are development-only. Vercel serverless filesystem is ephemeral, so the production backend must use an external persistent database such as Supabase/PostgreSQL and the planned Phase 5 synchronization. Do not commit or package the local DuckDB file as a substitute.

The API privacy gate suppresses cohort counts below 10 with HTTP 403.
