"""Logging configuration for the FastAPI backend."""
import logging
from logging.handlers import RotatingFileHandler

from backend.core.settings import SETTINGS, ensure_runtime_directories


def configure_logging() -> logging.Logger:
    ensure_runtime_directories()

    root_logger = logging.getLogger()
    if getattr(configure_logging, "_configured", False):
        return root_logger

    root_logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")

    if not any(isinstance(handler, RotatingFileHandler) for handler in root_logger.handlers):
        file_handler = RotatingFileHandler(
            SETTINGS.logs_dir / "app.log",
            maxBytes=1_000_000,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(logging.INFO)
        root_logger.addHandler(file_handler)

    if not any(isinstance(handler, logging.StreamHandler) for handler in root_logger.handlers):
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler.setLevel(logging.INFO)
        root_logger.addHandler(stream_handler)

    logging.getLogger("uvicorn.error").setLevel(logging.INFO)
    logging.getLogger("uvicorn.access").setLevel(logging.INFO)
    configure_logging._configured = True
    return root_logger
