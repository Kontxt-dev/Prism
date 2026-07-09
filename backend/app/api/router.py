from fastapi import APIRouter

from app.api.routes import auth, connections, health, preferences, projects, runs, tasks
from app.api.routes import registry, bridge_events, bridge_download, bridge_index
from app.api.routes.synthesis import synthesis_router
from app.config import settings
from app.mcp.server import mcp_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(auth.users_router)
api_router.include_router(preferences.preferences_router)
api_router.include_router(bridge_download.bridge_assets_router)
api_router.include_router(connections.router)
api_router.include_router(projects.projects_router)
api_router.include_router(registry.registry_router)
api_router.include_router(synthesis_router)
api_router.include_router(bridge_events.bridge_router)
api_router.include_router(bridge_index.bridge_index_router)
api_router.include_router(tasks.router)
api_router.include_router(runs.router)


@api_router.get("/")
async def api_root():
    return {"service": settings.app_name, "version": settings.app_version}


# MCP lives at /mcp (not under /api/v1 — Cursor's standard path)
mcp_standalone = APIRouter()
mcp_standalone.include_router(mcp_router)
