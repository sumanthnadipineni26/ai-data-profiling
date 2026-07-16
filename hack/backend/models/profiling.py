"""Pydantic request and response models for profiling endpoints."""
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ConnectionInfo(BaseModel):
    server: str | None = None
    database: str | None = None
    user: str | None = None
    password: str | None = None
    driver: str | None = None
    trusted_connection: str = "yes"


class ProfilingTextRequest(ConnectionInfo):
    schema_text: str = Field(..., min_length=1)
    description_text: str | None = None
    execute: bool = False
    force_refresh: bool = False


class ProfilingRunResponse(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    schema_hash: str
    table_count: int
    structured_check_count: int
    complex_check_count: int
    summary: dict[str, int] | None = None
    warnings: list[str] = Field(default_factory=list)
    run_id: int | None = None
    artifacts: dict[str, str | None]
    items: list[dict[str, Any]]


class DatabaseListResponse(BaseModel):
    server: str
    databases: list[str]


class DatabaseSchemaResponse(BaseModel):
    server: str
    database: str
    schema_data: dict[str, Any]


class RunListResponse(BaseModel):
    runs: list[dict[str, Any]]


class RunDetailResponse(BaseModel):
    run_id: int
    results: list[dict[str, Any]]
