# Dumroo Clinical Platform

Deterministic clinical-data pipeline, validated LangGraph queries, FastAPI API, Supabase batch synchronization, and a Next.js dashboard.

## Local development

### Deterministic pipeline — reproducible single command

```bash
uv sync
uv run python -m src.cli --data-dir <chemin>
```

Replace `<chemin>` with the directory containing the four CSV files. For the nested dataset used in this repository:

```bash
uv run python -m src.cli --data-dir ./coherent-clinical-data-csv/coherent-clinical-data-csv
```

### Tests

```bash
uv run pytest
```

### API and frontend

Start the API from the repository root:

```bash
uv run uvicorn src.api.main:app --reload --port 8010
```

Start the frontend in a second terminal:

```bash
cd frontend
npm install
npm run dev
```

The fixed local addresses are `http://localhost:8010` for the API and
`http://localhost:3010` for the dashboard.

The API uses DuckDB by default. Set `DATA_BACKEND=supabase` to read the synchronized PostgreSQL tables; the local pipeline remains DuckDB.

Copy `.env.example` to `.env` and provide local secrets. Never commit `.env`, CSV files, or DuckDB databases.

## Repository layout

- `src/pipeline/`: deterministic DuckDB ingest, normalization, privacy, metrics, and Supabase synchronization.
- `src/agent/`: Pydantic/LangGraph query generation and auto-repair.
- `src/api/`: FastAPI application.
- `src/db.py`: DuckDB/Supabase connection and SQL dialect selection.
- `main.py`: Vercel FastAPI entrypoint, mounted below `/api`.
- `frontend/`: Next.js App Router dashboard.
- `tests/`: pipeline, agent, API, and synchronization tests.

## Supabase synchronization

```bash
uv run python -m src.pipeline.sync_supabase --dry-run
uv run python -m src.pipeline.sync_supabase
```

Dry-run validates source volumes and target schema in a read-only PostgreSQL session and performs no writes. Only anonymous tables and aggregate audit metrics are synchronized; raw quarantine rows stay local.

## Frontend

From `frontend/`, use `npm run build` to verify a production build. Set
`NEXT_PUBLIC_API_URL` (for example, `http://localhost:8010` for local development)
in `frontend/.env.local`; no backend credentials belong in the frontend.

## Vercel deployment

Use two Vercel projects from this repository:

1. **Backend**: root directory `.`, Python 3.12, and the root `main.py` FastAPI entrypoint. Vercel uses `pyproject.toml` and `uv.lock` for dependencies. Configure `DATA_BACKEND=supabase`, `DATABASE_URL`, backend secrets, and `FRONTEND_URL` for CORS in Vercel environment variables.
2. **Frontend**: set its root directory to `frontend` and configure `NEXT_PUBLIC_API_URL` with the backend URL including `/api`, for example `https://<backend>.vercel.app/api`.

**Persistent data requirement:** local DuckDB files and CSV ingestion are development-only. Set `DATA_BACKEND=supabase` in production and ensure the anonymous, audit, quarantine-summary, and audit-metrics tables exist in Supabase. Do not commit or package the local DuckDB file as a substitute.

The API privacy gate suppresses cohort counts below 10 with HTTP 403.
