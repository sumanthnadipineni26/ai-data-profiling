"""Persisted run-history endpoints."""
from fastapi import APIRouter, HTTPException

from backend.core.settings import SETTINGS
from backend.models.profiling import RunDetailResponse, RunListResponse
from src.results_store import ResultsStore


router = APIRouter(prefix="/runs", tags=["Runs"])


def _store() -> ResultsStore:
    return ResultsStore(str(SETTINGS.database_dir / "profiling_results.sqlite"))


@router.get("", response_model=RunListResponse)
def list_runs(schema_hash: str | None = None) -> dict:
    store = _store()
    try:
        runs = store.list_runs(schema_hash)
    finally:
        store.close()
    return {"runs": runs}


@router.get("/{run_id}", response_model=RunDetailResponse)
def get_run(run_id: int) -> dict:
    store = _store()
    try:
        rows = store.get_run(run_id)
    finally:
        store.close()
    if not rows:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return {"run_id": run_id, "results": rows}
