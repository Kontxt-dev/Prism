import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_list_agent_releases(client: AsyncClient):
    res = await client.get("/api/v1/agent/releases")
    assert res.status_code == 200
    body = res.json()
    assert "version" in body
    assert isinstance(body["artifacts"], list)


@pytest.mark.asyncio
async def test_download_agent_release_missing(client: AsyncClient):
    res = await client.get("/api/v1/agent/releases/download/windows-amd64")
    assert res.status_code == 404
