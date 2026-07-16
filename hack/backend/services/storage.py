"""Helpers for filesystem artifact storage."""
from datetime import datetime
from pathlib import Path

from backend.core.settings import SETTINGS, ensure_runtime_directories


def make_run_slug(prefix: str, schema_hash: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{stamp}_{schema_hash[:8]}"


def save_text(path: Path, text: str) -> Path:
    ensure_runtime_directories()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def uploads_path(filename: str) -> Path:
    ensure_runtime_directories()
    return SETTINGS.uploads_dir / filename


def reports_path(filename: str) -> Path:
    ensure_runtime_directories()
    return SETTINGS.reports_dir / filename


def database_path(filename: str) -> Path:
    ensure_runtime_directories()
    return SETTINGS.database_dir / filename
