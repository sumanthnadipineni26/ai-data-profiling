"""Backend runtime settings.

This layer keeps the FastAPI app configuration separate from the existing
config.py used by the CLI and Streamlit entrypoints.
"""
from dataclasses import dataclass
from pathlib import Path
import os


@dataclass(frozen=True)
class Settings:
    app_name: str = "AI Data Profiling API"
    app_version: str = "0.1.0"
    api_prefix: str = "/api/v1"
    project_root: Path = Path(__file__).resolve().parents[2]
    uploads_dir: Path = Path(__file__).resolve().parents[2] / "uploads"
    reports_dir: Path = Path(__file__).resolve().parents[2] / "reports"
    logs_dir: Path = Path(__file__).resolve().parents[2] / "logs"
    database_dir: Path = Path(__file__).resolve().parents[2] / "database"
    frontend_dir: Path = Path(__file__).resolve().parents[2] / "frontend"
    cors_origins: tuple[str, ...] = tuple(
        origin.strip() for origin in os.getenv("CORS_ORIGINS", "*").split(",") if origin.strip()
    )


SETTINGS = Settings()


def ensure_runtime_directories() -> None:
    for path in (
        SETTINGS.uploads_dir,
        SETTINGS.reports_dir,
        SETTINGS.logs_dir,
        SETTINGS.database_dir,
        SETTINGS.frontend_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
