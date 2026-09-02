"""Parse and apply LLM semantic_parse blocks from the planning reasoner."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from app.planning.ledger import PlanningLedger

PatternKind = Literal["centralized_create", "extend_existing", "per_file", "unknown"]


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


@dataclass
class DecisionPattern:
    kind: PatternKind = "unknown"
    impl_files: list[str] = field(default_factory=list)
    surface_files: list[str] = field(default_factory=list)
    create_paths: list[str] = field(default_factory=list)
    wire_only_surfaces: bool = False


@dataclass
class SemanticParse:
    constraints: dict[str, Any] = field(default_factory=dict)
    decision_pattern: DecisionPattern = field(default_factory=DecisionPattern)
    grounding: dict[str, Any] = field(default_factory=dict)
    non_goals: list[str] = field(default_factory=list)
    confidence: float = 0.0

    @property
    def exclude_paths(self) -> set[str]:
        raw = self.grounding.get("exclude_paths") or []
        return {_norm(str(p)) for p in raw if _norm(str(p))}

    @property
    def impl_seeds(self) -> list[str]:
        raw = self.grounding.get("impl_seeds") or []
        return [_norm(str(p)) for p in raw if _norm(str(p))]

    @property
    def surface_targets(self) -> list[str]:
        raw = self.grounding.get("surface_targets") or []
        return [_norm(str(p)) for p in raw if _norm(str(p))]


def _parse_decision_pattern(raw: dict[str, Any] | None) -> DecisionPattern:
    if not isinstance(raw, dict):
        return DecisionPattern()
    kind = str(raw.get("kind") or "unknown")
    if kind not in ("centralized_create", "extend_existing", "per_file", "unknown"):
        kind = "unknown"
    return DecisionPattern(
        kind=kind,  # type: ignore[arg-type]
        impl_files=[_norm(str(p)) for p in (raw.get("impl_files") or []) if _norm(str(p))],
        surface_files=[_norm(str(p)) for p in (raw.get("surface_files") or []) if _norm(str(p))],
        create_paths=[_norm(str(p)) for p in (raw.get("create_paths") or []) if _norm(str(p))],
        wire_only_surfaces=bool(raw.get("wire_only_surfaces")),
    )


def parse_semantic_block(data: dict[str, Any] | None) -> SemanticParse:
    if not isinstance(data, dict):
        return SemanticParse()
    sp = data.get("semantic_parse")
    if not isinstance(sp, dict):
        sp = data
    cons = sp.get("constraints") if isinstance(sp.get("constraints"), dict) else {}
    grounding = sp.get("grounding") if isinstance(sp.get("grounding"), dict) else {}
    return SemanticParse(
        constraints=dict(cons or {}),
        decision_pattern=_parse_decision_pattern(
            sp.get("decision_pattern") if isinstance(sp.get("decision_pattern"), dict) else {}
        ),
        grounding=dict(grounding or {}),
        non_goals=[str(x) for x in (sp.get("non_goals") or data.get("non_goals") or []) if x],
        confidence=float(data.get("confidence") or sp.get("confidence") or 0.0),
    )


def apply_semantic_parse(ledger: PlanningLedger, data: dict[str, Any] | None) -> SemanticParse:
    parsed = parse_semantic_block(data)
    ledger.progress["semantic_parse"] = {
        "constraints": parsed.constraints,
        "decision_pattern": {
            "kind": parsed.decision_pattern.kind,
            "impl_files": parsed.decision_pattern.impl_files,
            "surface_files": parsed.decision_pattern.surface_files,
            "create_paths": parsed.decision_pattern.create_paths,
            "wire_only_surfaces": parsed.decision_pattern.wire_only_surfaces,
        },
        "grounding": parsed.grounding,
        "non_goals": parsed.non_goals,
        "confidence": parsed.confidence,
    }
    if parsed.impl_seeds:
        ledger.progress["impl_seeds"] = parsed.impl_seeds
    if parsed.surface_targets:
        ledger.progress["surface_targets"] = parsed.surface_targets
    cons = parsed.constraints
    if cons.get("no_per_file_fanout"):
        ledger.progress["constraints"] = dict(cons)
    if parsed.non_goals:
        intent = ledger.task_ledger.setdefault("intent", {})
        existing = [str(x) for x in (intent.get("non_goals") or [])]
        for ng in parsed.non_goals:
            if ng not in existing:
                existing.append(ng)
        intent["non_goals"] = existing
    return parsed


def get_semantic_parse(ledger: PlanningLedger) -> SemanticParse:
    return parse_semantic_block({"semantic_parse": ledger.progress.get("semantic_parse") or {}})
