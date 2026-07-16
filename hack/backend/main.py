"""FastAPI application entrypoint.

Run with:
    uvicorn backend.main:app --reload
"""
from fastapi import FastAPI

from backend.api.router import api_router
from backend.core.exceptions import register_exception_handlers
from backend.core.logging import configure_logging
from backend.core.middleware import install_middlewares
from backend.core.settings import SETTINGS, ensure_runtime_directories


ensure_runtime_directories()
configure_logging()

app = FastAPI(
    title=SETTINGS.app_name,
    version=SETTINGS.app_version,
    description=(
        "FastAPI wrapper around the existing AI Data Profiling modules. "
        "It keeps the CLI and Streamlit paths intact while adding API access."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
)

install_middlewares(app)
register_exception_handlers(app)
app.include_router(api_router, prefix=SETTINGS.api_prefix)


@app.get("/", tags=["Health"])
def root() -> dict:
    return {
        "status": "ok",
        "service": SETTINGS.app_name,
        "version": SETTINGS.app_version,
        "docs": "/docs",
    }
