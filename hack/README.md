# AI Data Profiling Agent

Give it a `schema.sql` file or a live database connection, and it will generate profiling checks, optionally execute them against SQL Server, verify findings, and persist results.

## What is included
- Deterministic rule engine for structured checks
- Gemini-backed phrasing and complex cross-table checks
- SQL Server execution with read-only safety checks
- Markdown report generation and SQLite persistence
- Streamlit UI and FastAPI backend

## Project layout
- `main.py` - CLI entrypoint
- `app.py` - Streamlit UI
- `backend/` - FastAPI service
- `src/` - shared AI/data-profiling modules
- `sample_data/` - example schema and description files
- `output/` - CLI artifacts
- `reports/`, `uploads/`, `logs/`, `database/` - backend artifacts

## Install
```bash
pip install -r requirements.txt
```

## Run the CLI
```bash
python main.py --schema sample_data/schema.sql
```

## Run the Streamlit UI
```bash
streamlit run app.py
```

## Run the FastAPI backend
```bash
uvicorn backend.main:app --reload
```

## FastAPI endpoints
- Swagger UI: `/docs`
- ReDoc: `/redoc`
- Health: `GET /api/v1/health`
- Run profiling from text: `POST /api/v1/profiling/run`
- Run profiling from uploads: `POST /api/v1/profiling/run-upload`
- List databases: `POST /api/v1/databases/list`
- Load schema from a live database: `POST /api/v1/databases/schema`
- List saved runs: `GET /api/v1/runs`
- Get a saved run: `GET /api/v1/runs/{run_id}`

## Output locations
- CLI questions: `output/profiling_questions.json`
- CLI SQL: `output/queries.sql`
- CLI report: `output/profiling_report.md` when `--execute` is used
- CLI results DB: `output/profiling_results.sqlite` when `--execute` is used
- Backend uploads: `uploads/`
- Backend reports: `reports/`
- Backend logs: `logs/`
- Backend results DB: `database/profiling_results.sqlite`
