from fastapi import APIRouter

from app.api.routes import (
    agent_releases,
    auth,
    chat,
    connectors,
    context_brain,
    evaluation,
    extension,
    gpt,
    health,
    intelligence,
    mcp,
    ops,
    project_eval,
    teams,
    usage,
    work,
)
from app.config import settings

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(agent_releases.router)
api_router.include_router(auth.router)
api_router.include_router(auth.users_router)
api_router.include_router(teams.router)
api_router.include_router(connectors.router)
api_router.include_router(intelligence.router)
api_router.include_router(intelligence.agent_router)
api_router.include_router(intelligence.intelligence_router)
api_router.include_router(gpt.router)
api_router.include_router(extension.router)
api_router.include_router(mcp.router)
api_router.include_router(context_brain.router)
api_router.include_router(chat.router)
api_router.include_router(work.router)
api_router.include_router(work.webhooks_router)
api_router.include_router(evaluation.router)
api_router.include_router(project_eval.router)
api_router.include_router(ops.router)
api_router.include_router(usage.router)


@api_router.get("/")
async def api_root():
    return {"service": settings.app_name, "version": settings.app_version}
