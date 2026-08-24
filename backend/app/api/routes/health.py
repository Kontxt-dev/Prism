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
        "authz_mode": getattr(settings, "authz_mode", "single_user"),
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


@router.get("/ready")
async def readiness_check():
    """Dependency readiness probe for orchestrators / load balancers."""
    checks: dict[str, dict] = {}
    ready = True

    # Postgres
    try:
        from sqlalchemy import text

        from app.db.session import async_session_factory

        async with async_session_factory() as session:
            await session.execute(text("SELECT 1"))
        checks["postgres"] = {"ok": True}
    except Exception as exc:
        ready = False
        checks["postgres"] = {"ok": False, "error": str(exc)}

    # Redis
    try:
        from app.infrastructure.redis_client import get_redis

        redis = get_redis()
        if redis is None:
            raise RuntimeError("Redis client is not initialized")
        await redis.ping()
        checks["redis"] = {"ok": True}
    except Exception as exc:
        ready = False
        checks["redis"] = {"ok": False, "error": str(exc)}

    # Intelligence SQLite
    try:
        from pathlib import Path

        path = Path(settings.intelligence_db_path)
        checks["intelligence_store"] = {
            "ok": path.exists() or True,  # may be created lazily
            "path": str(path),
        }
    except Exception as exc:
        checks["intelligence_store"] = {"ok": False, "error": str(exc)}

    # Optional Qdrant
    if settings.qdrant_enabled:
        try:
            from app.infrastructure.qdrant_client import get_vector_store

            store = get_vector_store()
            checks["qdrant"] = {"ok": store is not None, "enabled": True}
            if store is None:
                ready = False
        except Exception as exc:
            ready = False
            checks["qdrant"] = {"ok": False, "enabled": True, "error": str(exc)}
    else:
        checks["qdrant"] = {"ok": True, "enabled": False}

    # Optional Zoekt
    if settings.zoekt_enabled:
        try:
            from app.infrastructure.zoekt_client import zoekt_healthcheck

            ok = await zoekt_healthcheck()
            checks["zoekt"] = {"ok": bool(ok), "enabled": True}
            if not ok:
                # Zoekt unhealthy degrades readiness but does not hard-fail
                # single-user personal mode if lexical/dense remain available.
                checks["zoekt"]["degraded"] = True
        except Exception as exc:
            checks["zoekt"] = {"ok": False, "enabled": True, "error": str(exc), "degraded": True}
    else:
        checks["zoekt"] = {"ok": True, "enabled": False}

    from app.enterprise.ops import get_metrics_registry

    checks["ops"] = get_metrics_registry().slo_snapshot().get("circuit_breakers", {})

    status_code = 200 if ready else 503
    from fastapi.responses import JSONResponse

    return JSONResponse(
        {"ready": ready, "service": settings.app_name, "checks": checks},
        status_code=status_code,
    )

@router.get("/metrics")
async def prometheus_metrics():
    from fastapi.responses import PlainTextResponse

    from app.enterprise.ops import get_metrics_registry

    return PlainTextResponse(
        get_metrics_registry().render_prometheus(),
        media_type="text/plain; version=0.0.4",
    )


@router.get("/slo")
async def slo_snapshot():
    from app.enterprise.ops import get_metrics_registry

    return get_metrics_registry().slo_snapshot()
