"""Bridge-assisted remote indexing API.

When the backend runs in Docker on a different machine than the Bridge,
it cannot read the user's local filesystem. The Bridge scans locally and
pushes file metadata + content in batches.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.dependencies import get_db
from app.core.logging import get_logger
from app.indexer.service import get_indexer
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.bridge_index import BridgeIndexPushRequest, BridgeIndexPushResponse

bridge_index_router = APIRouter(prefix="/bridge", tags=["bridge"])
logger = get_logger(__name__)


@bridge_index_router.post("/index/push", response_model=BridgeIndexPushResponse)
async def push_index_batch(
    body: BridgeIndexPushRequest,
    session=Depends(get_db),
) -> BridgeIndexPushResponse:
    conn_repo = ConnectionRepository(session)
    connection = await conn_repo.get_by_device_token(body.device_token)
    if connection is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown device_token")

    proj_repo = ProjectRepository(session)
    project = await proj_repo.get_by_id_for_user(body.project_id, connection.user_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    # Verify host_root matches (normalize slashes for comparison)
    expected = (project.host_root_path or project.root_path).replace("\\", "/").rstrip("/")
    actual = body.host_root.replace("\\", "/").rstrip("/")
    if expected.lower() != actual.lower():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="host_root does not match project",
        )

    indexer = get_indexer()
    file_count, index_status = await indexer.ingest_remote_batch(
        project_id=body.project_id,
        host_root=body.host_root,
        files=body.files,
        done=body.done,
        deep=body.deep,
        batch_index=body.batch_index,
        total_batches=body.total_batches,
    )

    logger.info(
        "bridge.index.push",
        project_id=str(body.project_id),
        accepted=len(body.files),
        done=body.done,
        file_count=file_count,
    )

    return BridgeIndexPushResponse(
        accepted=len(body.files),
        project_id=body.project_id,
        file_count=file_count,
        index_status=index_status,
        message="batch accepted" if not body.done else "index complete",
    )
