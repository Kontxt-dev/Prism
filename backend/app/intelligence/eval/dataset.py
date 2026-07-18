"""Eval dataset loading for Phase E continuous quality."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class EvalCase:
    """One localization query with ground-truth files and/or symbols."""

    id: str
    query: str
    query_class: str
    expected_paths: tuple[str, ...] = ()
    expected_qualified_names: tuple[str, ...] = ()
    k: int = 5
    # Optional provenance for historical issue/PR style cases
    source_type: str = "synthetic"  # synthetic | issue_pr | stack_trace | feature | refactor | parity
    notes: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvalSuite:
    name: str
    version: str
    cases: tuple[EvalCase, ...]
    root_src: Path | None = None

    def by_class(self, query_class: str) -> list[EvalCase]:
        return [c for c in self.cases if c.query_class == query_class]


def load_eval_suite(suite_dir: Path | str) -> EvalSuite:
    """Load an eval suite directory containing cases.json (+ optional src/)."""
    root = Path(suite_dir)
    cases_path = root / "cases.json"
    if not cases_path.is_file():
        raise FileNotFoundError(f"Missing eval cases: {cases_path}")

    payload = json.loads(cases_path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        meta = {"name": root.name, "version": "1"}
        raw_cases = payload
    else:
        meta = {
            "name": payload.get("name") or root.name,
            "version": str(payload.get("version") or "1"),
        }
        raw_cases = payload.get("cases") or []

    cases: list[EvalCase] = []
    for idx, row in enumerate(raw_cases):
        if not isinstance(row, dict):
            continue
        query = str(row.get("query") or "").strip()
        if not query:
            continue
        cases.append(
            EvalCase(
                id=str(row.get("id") or f"case-{idx + 1}"),
                query=query,
                query_class=str(row.get("query_class") or row.get("class") or "general"),
                expected_paths=tuple(row.get("expected_paths") or []),
                expected_qualified_names=tuple(
                    row.get("expected_qualified_names") or row.get("expected_symbols") or []
                ),
                k=int(row.get("k") or 5),
                source_type=str(row.get("source_type") or "synthetic"),
                notes=str(row.get("notes") or ""),
                meta={k: v for k, v in row.items() if k not in {
                    "id",
                    "query",
                    "query_class",
                    "class",
                    "expected_paths",
                    "expected_qualified_names",
                    "expected_symbols",
                    "k",
                    "source_type",
                    "notes",
                }},
            )
        )

    src = root / "src"
    return EvalSuite(
        name=meta["name"],
        version=meta["version"],
        cases=tuple(cases),
        root_src=src if src.is_dir() else None,
    )
