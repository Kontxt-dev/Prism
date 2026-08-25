from __future__ import annotations

import httpx
import pytest

from app.infrastructure.zoekt_client import ZoektClient


@pytest.mark.asyncio
async def test_zoekt_client_parses_legacy_matches() -> None:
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


@pytest.mark.asyncio
async def test_zoekt_client_parses_line_matches() -> None:
    """Current zoekt-webserver API shape (Files + LineMatches, base64 Line)."""
    import base64

    line = "export async function jwtVerify(token) {"
    payload = {
        "Result": {
            "Files": [
                {
                    "FileName": "packages/enforcement/src/jwt.js",
                    "Repository": "prism-55a95963-e7d9-4a4f-be67-03083785a079",
                    "Score": 10.0,
                    "LineMatches": [
                        {
                            "LineNumber": 42,
                            "Line": base64.b64encode(line.encode()).decode(),
                            "Score": 3.5,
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
        matches = await zoekt.search(
            "jwtVerify",
            repo_filter="repo:^prism-55a95963-e7d9-4a4f-be67-03083785a079$",
        )

    assert len(matches) == 1
    assert matches[0].file_path == "packages/enforcement/src/jwt.js"
    assert matches[0].line == 42
    assert matches[0].preview == "export async function jwtVerify(token) {"
    assert matches[0].score == 3.5
