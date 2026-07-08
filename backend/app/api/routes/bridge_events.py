"""F20 — Bridge event ingestion API.

Bridge CLI calls:
  POST /bridge/events        — single event
  POST /bridge/events/batch  — multiple events in one request
"""
from fastapi import APIRouter, Depends

from app.api.dependencies import get_db
from app.bridge.event_handler import BridgeEventHandler
from app.core.logging import get_logger
from app.schemas.bridge import BridgeEventBatchRequest, BridgeEventRequest, BridgeEventResponse

bridge_router = APIRouter(prefix="/bridge", tags=["bridge"])
logger = get_logger(__name__)


@bridge_router.post("/events", response_model=BridgeEventResponse)
async def ingest_event(
    body: BridgeEventRequest,
    session=Depends(get_db),
) -> BridgeEventResponse:
    logger.info(
        "bridge.event.received",
        event_type=body.event_type,
        project_root=body.project_root,
        source=body.payload.get("source"),
    )
    handler = BridgeEventHandler(session)
    try:
        project_id = await handler.handle(body)
    except ValueError as exc:
        from fastapi import HTTPException, status
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    index_request = None
    if project_id and body.project_root and body.event_type.value == "workspace_opened":
        from app.services.path_mapper import path_mapper

        container_root = path_mapper.to_container(body.project_root)
        if path_mapper.needs_remote_index(body.project_root, container_root):
            index_request = {
                "project_id": str(project_id),
                "host_root": body.project_root,
                "deep": False,
            }

    return BridgeEventResponse(
        accepted=1,
        project_id=project_id,
        message="event accepted",
        index_request=index_request,
    )


@bridge_router.post("/events/batch", response_model=BridgeEventResponse)
async def ingest_events_batch(
    body: BridgeEventBatchRequest,
    session=Depends(get_db),
) -> BridgeEventResponse:
    handler = BridgeEventHandler(session)
    accepted = 0
    last_project_id = None

    for event in body.events:
        try:
            project_id = await handler.handle(event)
            accepted += 1
            if project_id:
                last_project_id = project_id
        except Exception as exc:  # noqa: BLE001
            logger.warning("bridge.batch.event_failed", error=str(exc))

    return BridgeEventResponse(
        accepted=accepted,
        project_id=last_project_id,
        message=f"{accepted}/{len(body.events)} events accepted",
    )
