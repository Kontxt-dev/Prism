"""MCP authentication helpers.

Bridge passes X-Prism-Token: <device_token> in MCP requests.
We resolve device_token → user_id so tools can query on behalf of the user.
"""
from uuid import UUID

from fastapi import Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.repositories.connection_repository import ConnectionRepository


async def resolve_mcp_user(x_prism_token: str = Header(...)) -> UUID:
    """FastAPI dependency — resolves device token to user_id."""
    async for session in get_db_session():
        repo = ConnectionRepository(session)
        connection = await repo.get_by_device_token(x_prism_token)
        if connection is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid MCP token")
        return connection.user_id
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Auth error")
