from __future__ import annotations

import httpx
import pytest

from app.infrastructure.zoekt_client import ZoektClient


@pytest.mark.asyncio
async def test_zoekt_client_parses_matches() -> None:
    payload = {
        "Result": {
            "FileMatches": [
                {
                    "FileName": "src/app.py",
                    "Score": 2.0,
                    "Matches": [
                        {
                            "LineNum": 12,
                            "Fragments": [{"Line": "def foo():"}],
                        }
                    ],
                }
            ]
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://zoekt") as client:
        zoekt = ZoektClient("http://zoekt", client=client)
        matches = await zoekt.search("foo")

    assert matches
    assert matches[0].file_path == "src/app.py"
    assert matches[0].line == 12
    assert matches[0].preview == "def foo():"
