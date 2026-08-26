"""Shadow-traffic / canary helpers for answer-quality rollouts.

Production questions are hashed; labels must be human-approved before promotion.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ShadowLabel:
    query_hash: str
    approved: bool = False
    notes: str = ""
    tags: list[str] = field(default_factory=list)


def redact_query_hash(query: str) -> str:
    return hashlib.sha256((query or "").encode("utf-8")).hexdigest()


def canary_admit(*, error_budget_exhausted: bool, shadow_ok: bool) -> bool:
    """One-click rollback stays available when budgets are exhausted."""
    if error_budget_exhausted:
        return False
    return shadow_ok


def load_labels(path: str) -> list[ShadowLabel]:
    raw = json.loads(open(path, encoding="utf-8").read())
    return [ShadowLabel(**row) for row in raw]


def dump_labels(labels: list[ShadowLabel]) -> list[dict[str, Any]]:
    return [asdict(x) for x in labels]
