"""Health and readiness endpoints."""
from fastapi import APIRouter

from backend.core.settings import SETTINGS


router = APIRouter(tags=["Health"])


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "service": SETTINGS.app_name, "version": SETTINGS.app_version}
