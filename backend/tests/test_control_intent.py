"""Golden tests for TaskIntent triage."""

from __future__ import annotations

import pytest

from app.control.intent import triage_intent
from app.schemas.task_intent import BlastRadius, TaskKind


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query,kind",
    [
        ("Where is ContextAssembler defined?", TaskKind.LOCATE),
        ("How does hybrid retrieval merge hits?", TaskKind.EXPLAIN),
        ("Fix the preToolUse empty stdout bug", TaskKind.FIX),
        ("Add a control plane compose endpoint", TaskKind.IMPLEMENT_NEW),
        ("Refactor prompt_formatter into contracts", TaskKind.REFACTOR),
        ("Write unit tests for intent triage", TaskKind.TEST),
        ("Update the README with MCP smoke steps", TaskKind.DOCS),
        ("Bump dependency versions in CI", TaskKind.CHORE),
    ],
)
async def test_rule_triage_kinds(query: str, kind: TaskKind) -> None:
    intent = await triage_intent(query, llm=None)
    assert intent.kind == kind


@pytest.mark.asyncio
async def test_tiny_fix_blast() -> None:
    intent = await triage_intent("quick typo fix in README", llm=None)
    assert intent.kind == TaskKind.FIX
    assert intent.blast_radius == BlastRadius.TINY


@pytest.mark.asyncio
async def test_big_rewrite_needs_strong_tier() -> None:
    intent = await triage_intent(
        "rewrite the entire architecture across the repo",
        llm=None,
    )
    assert intent.blast_radius == BlastRadius.BIG
