from fastapi import APIRouter

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)
router = APIRouter()


@router.get("/health")
async def health_check():
    logger.debug("health.check")
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
    }
