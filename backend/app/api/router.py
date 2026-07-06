from fastapi import APIRouter

from app.api.routes import auth, connections, health, preferences, projects, runs, tasks
from app.config import settings

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(auth.users_router)
api_router.include_router(preferences.preferences_router)
api_router.include_router(connections.router)
api_router.include_router(projects.projects_router)
api_router.include_router(tasks.router)
api_router.include_router(runs.router)


@api_router.get("/")
async def api_root():
    return {"service": settings.app_name, "version": settings.app_version}
