"""Profiling endpoints that reuse the existing AI pipeline."""
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from backend.models.profiling import ProfilingRunResponse, ProfilingTextRequest
from backend.services.profiling_service import run_profile_analysis


router = APIRouter(prefix="/profiling", tags=["Profiling"])


@router.post("/run", response_model=ProfilingRunResponse)
def run_profile(request: ProfilingTextRequest) -> dict:
    if not request.schema_text.strip():
        raise HTTPException(status_code=400, detail="schema_text is required")
    return run_profile_analysis(
        schema_text=request.schema_text,
        description_text=request.description_text,
        execute=request.execute,
        force_refresh=request.force_refresh,
        connection=request.model_dump(include={"server", "database", "user", "password", "driver", "trusted_connection"}),
        source_prefix="api-text",
    )


@router.post("/run-upload", response_model=ProfilingRunResponse)
async def run_profile_upload(
    schema_file: UploadFile = File(...),
    description_file: UploadFile | None = File(None),
    execute: bool = Form(False),
    force_refresh: bool = Form(False),
    server: str | None = Form(None),
    database: str | None = Form(None),
    user: str | None = Form(None),
    password: str | None = Form(None),
    driver: str | None = Form(None),
    trusted_connection: str | None = Form(None),
) -> dict:
    schema_text = (await schema_file.read()).decode("utf-8")
    description_text = None
    if description_file is not None:
        description_text = (await description_file.read()).decode("utf-8")
    return run_profile_analysis(
        schema_text=schema_text,
        description_text=description_text,
        execute=execute,
        force_refresh=force_refresh,
        connection={
            "server": server,
            "database": database,
            "user": user,
            "password": password,
            "driver": driver,
            "trusted_connection": trusted_connection,
        },
        source_prefix=Path(schema_file.filename or "upload").stem,
    )
