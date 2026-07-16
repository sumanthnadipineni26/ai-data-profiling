"""Aggregates all API routers."""
from fastapi import APIRouter

from backend.api.routes.databases import router as databases_router
from backend.api.routes.health import router as health_router
from backend.api.routes.profiling import router as profiling_router
from backend.api.routes.runs import router as runs_router


api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(profiling_router)
api_router.include_router(databases_router)
api_router.include_router(runs_router)
