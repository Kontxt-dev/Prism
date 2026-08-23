from fastapi import APIRouter

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)
router = APIRouter()


@router.get("/health")
async def health_check():
    """Health check endpoint with indexing queue status.
    
    Returns basic service health plus detailed indexing queue metrics.
    """
    logger.debug("health.check")
    
    response = {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
    }
    
    # Add indexing queue status
    try:
        from app.index.metrics import collect_all_metrics
        
        indexing_metrics = await collect_all_metrics()
        response["indexing"] = {
            "queue_lag": indexing_metrics.get("queue_lag"),
            "queue_length": indexing_metrics.get("queue_length"),
            "dlq_depth": indexing_metrics.get("dlq_depth"),
            "status": "healthy" if indexing_metrics.get("dlq_depth", 0) < 10 else "degraded",
        }
    except Exception as exc:
        logger.warning("health.indexing_metrics_failed", error=str(exc))
        response["indexing"] = {
            "status": "unknown",
            "error": str(exc),
        }
    
    return response
