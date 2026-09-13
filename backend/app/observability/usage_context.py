"""Request/job-scoped attribution for LLM calls.

The LLM gateway is a process-wide singleton shared by HTTP requests, chat
streams, and background enrichment workers, so it cannot know who a call is
for.  Rather than thread ``user_id`` through ~15 call sites, callers set a
context variable at the boundary (HTTP dependency, chat turn, worker job) and
the gateway reads it when it records usage.  This mirrors how
``app.core.logging.bind_context`` already propagates correlation ids.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Iterator

# Stable operation labels — the axis that answers "what are these tokens for".
OP_UNKNOWN = "unknown"
OP_CHAT_ANSWER = "chat.answer"
OP_CHAT_TOOL_LOOP = "chat.tool_loop"
OP_CHAT_TITLE = "chat.title"
OP_CHAT_CANVAS = "chat.canvas"
OP_CHAT_MEMORY = "chat.memory"
OP_RETRIEVAL_OBLIGATIONS = "retrieval.obligations"
OP_RETRIEVAL_RERANK = "retrieval.rerank_listwise"
OP_RETRIEVAL_ANSWERABILITY = "retrieval.answerability"
OP_CONTEXT_ASSEMBLE = "context.assemble"
OP_ENRICH_SYMBOL_SUMMARY = "enrich.symbol_summary"
OP_ENRICH_CHUNK_CONTEXT = "enrich.chunk_context"
OP_WORK_ENRICH = "work.enrich"
OP_WORK_LINK_RERANK = "work.link_rerank"
OP_EVAL_MAP = "eval.map"
OP_EVAL_HONESTY = "eval.honesty"
OP_EVAL_CONTRACT = "eval.contract"
OP_EVAL_TESTS = "eval.tests"
OP_EVAL_ARCHITECTURE = "eval.architecture"
OP_EVAL_SECURITY = "eval.security"
OP_EVAL_VALIDATE = "eval.validate"
OP_EVAL_WRITER = "eval.writer"
OP_EVAL_MUTANT = "eval.mutant"

KNOWN_OPERATIONS = frozenset(
    {
        OP_UNKNOWN,
        OP_CHAT_ANSWER,
        OP_CHAT_TOOL_LOOP,
        OP_CHAT_TITLE,
        OP_CHAT_CANVAS,
        OP_CHAT_MEMORY,
        OP_RETRIEVAL_OBLIGATIONS,
        OP_RETRIEVAL_RERANK,
        OP_RETRIEVAL_ANSWERABILITY,
        OP_CONTEXT_ASSEMBLE,
        OP_ENRICH_SYMBOL_SUMMARY,
        OP_ENRICH_CHUNK_CONTEXT,
        OP_WORK_ENRICH,
        OP_WORK_LINK_RERANK,
        OP_EVAL_MAP,
        OP_EVAL_HONESTY,
        OP_EVAL_CONTRACT,
        OP_EVAL_TESTS,
        OP_EVAL_ARCHITECTURE,
        OP_EVAL_SECURITY,
        OP_EVAL_VALIDATE,
        OP_EVAL_WRITER,
        OP_EVAL_MUTANT,
    }
)

BILLING_ACTOR_USER = "user"
BILLING_ACTOR_SYSTEM = "system"


@dataclass(frozen=True)
class UsageContext:
    """Who a Vertex call is billed to, and what it was for."""

    user_id: str | None = None
    org_id: str | None = None
    project_id: str | None = None
    conversation_id: str | None = None
    operation: str = OP_UNKNOWN
    # "user" — someone is waiting on this call.
    # "system" — background work attributed to the project owner.
    billing_actor: str = BILLING_ACTOR_USER
    correlation_id: str | None = None

    def as_labels(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "org_id": self.org_id,
            "project_id": self.project_id,
            "conversation_id": self.conversation_id,
            "operation": self.operation,
            "billing_actor": self.billing_actor,
            "correlation_id": self.correlation_id,
        }


_ctx: ContextVar[UsageContext | None] = ContextVar("llm_usage_ctx", default=None)

_FIELDS = frozenset(UsageContext.__dataclass_fields__)


def _clean(overrides: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in overrides.items() if k in _FIELDS and v is not None}


def current_usage_context() -> UsageContext | None:
    return _ctx.get()


def set_usage_context(**overrides: Any) -> UsageContext:
    """Merge ``overrides`` onto the current context without a restore token.

    Used at the HTTP boundary, where the request scope ends with the task.
    """
    base = _ctx.get() or UsageContext()
    merged = replace(base, **_clean(overrides))
    _ctx.set(merged)
    return merged


def clear_usage_context() -> None:
    _ctx.set(None)


@contextmanager
def usage_scope(**overrides: Any) -> Iterator[UsageContext]:
    """Scope attribution to a block, restoring the previous context on exit."""
    base = _ctx.get() or UsageContext()
    merged = replace(base, **_clean(overrides))
    token = _ctx.set(merged)
    try:
        yield merged
    finally:
        _ctx.reset(token)


def resolve_operation(default: str) -> str:
    """The scope's operation, falling back to the gateway method's default."""
    ctx = _ctx.get()
    if ctx is None or ctx.operation == OP_UNKNOWN or not ctx.operation:
        return default
    return ctx.operation
